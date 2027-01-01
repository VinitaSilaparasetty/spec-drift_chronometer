import hashlib
import json
import logging
import os
import re
import subprocess
import time
import uuid
from datetime import datetime

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from mangum import Mangum

logger = logging.getLogger("warden")

DEMO_MODE = os.environ.get("DEMO_MODE", "true").lower() in ("1", "true", "yes")
DRIFT_THRESHOLD = float(os.environ.get("DRIFT_THRESHOLD", "0.0075"))
AUDIT_RETENTION_DAYS = int(os.environ.get("AUDIT_RETENTION_DAYS", "90"))
DYNAMODB_TABLE_NAME = os.environ.get("DYNAMODB_TABLE_NAME", "")

# Scoring calibration and gate parameters. Named here so the thresholds that
# decide whether the gate fires are in one place rather than buried in formulas.
_MIN_DOMAIN_TOKEN_LEN = 5  # tokens shorter than this carry no domain signal
_MIN_DIFF_TOKENS = 4  # below this the diff is too small to score
_SOVEREIGN_ZONE_MAX = 0.45  # raw-divergence breakpoints used by _map_drift_score
_MONITORING_ZONE_MAX = 0.72
# Production scorer calibration. Real code diffs are mostly unfamiliar vocabulary
# even when they follow the intent, so the gate fires only above a high novelty
# breakpoint rather than at half. Measured against tests/cases/drift_labels.csv;
# see EVAL.md for the margin and its limits.
_DRIFT_FIRE_BREAKPOINT = 0.84  # raw novelty above which the production gate fires
_SCORE_FLOOR = 0.001  # raw 0 maps here, no novelty
_SCORE_CEILING = 0.014  # raw 1 maps here, the top of the dashboard range
# Intent-padding guard thresholds. A spec line this dense with domain tokens and
# this short on connective words is a pasted token list, not prose intent.
_DUMP_LINE_MIN_TOKENS = 12  # the busiest real spec line of this shape has eight
_DUMP_LINE_MAX_FUNCTION_WORDS = 1
_DEMO_MIN_JUSTIFICATION_LEN = 20  # demo evaluator approves justifications longer than this
_HTTP_SERVICE_UNAVAILABLE = 503

# CORS: allow all origins in DEMO_MODE; lock to explicit list in production.
# Set CORS_ORIGINS=https://your-frontend.com,https://other.com in production.
_raw_cors = os.environ.get("CORS_ORIGINS", "")
CORS_ORIGINS = [o.strip() for o in _raw_cors.split(",") if o.strip()] or ["*"]

app = FastAPI(title="Spec-Drift Chronometer")

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=CORS_ORIGINS != ["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Semantic diff analysis: computes a drift score instead of hardcoded scenario values.

_BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.join(_BACKEND_DIR, "..")
_SAMPLE_DIFFS_DIR = os.path.join(_BACKEND_DIR, "sample_diffs")

# Gate state machine: CLEAR -> TRIGGERED -> PENDING -> RESOLVED
_demo_state: dict = {
    "gate_status": "CLEAR",
    "gate_justification": None,
    "gate_decision": None,
    "gate_reasoning": None,
}

# Tracks which sample diff we are on and the last computed score
_diff_state: dict = {
    "sample_index": 0,
    "last_score": 0.0012,
    "last_diff_name": "",
    "spec_vault_dir": None,  # None = not yet probed, "" = not found
}

# DEMO_MODE only: polls to stay in RESOLVING before the gate re-arms. The public
# demo shares one process across visitors, so without this the first visitor to
# resolve the gate leaves it resolved for everyone after them.
DEMO_REARM_POLLS = int(os.environ.get("DEMO_REARM_POLLS", "10"))
_demo_cycle: dict = {"resolving_polls": 0}

# Tokens that carry no architectural signal: filtered out before comparison.
_CODE_STOP = frozenset(
    {
        # Python primitives and builtins
        "false",
        "true",
        "none",
        "bool",
        "list",
        "dict",
        "float",
        "bytes",
        "tuple",
        "isinstance",
        "hasattr",
        "getattr",
        "setattr",
        "property",
        "super",
        "range",
        "enumerate",
        "classmethod",
        "staticmethod",
        # Common code verbs with no domain meaning
        "print",
        "write",
        "encode",
        "decode",
        "format",
        "split",
        "join",
        "lower",
        "upper",
        "strip",
        "replace",
        "append",
        "extend",
        "update",
        "close",
        "yield",
        "raise",
        "break",
        "continue",
        "return",
        # Generic nouns that appear in every codebase
        "class",
        "event",
        "object",
        "method",
        "instance",
        "logger",
        "error",
        "query",
        "index",
        "result",
        "message",
        "content",
        "param",
        "value",
        "values",
        "count",
        "field",
        "entry",
        "client",
        "server",
        "async",
        "await",
        "scope",
        "items",
    }
)


def _tokenize(text: str) -> set:
    """Domain tokens of at least _MIN_DOMAIN_TOKEN_LEN chars, with code boilerplate removed."""
    parts = re.split(r"[^a-zA-Z0-9]+", text)
    return {
        p.lower()
        for p in parts
        if len(p) >= _MIN_DOMAIN_TOKEN_LEN and not p.isdigit() and p.lower() not in _CODE_STOP
    }


# Connective English words. Prose intent is full of them; a pasted list of code
# identifiers has almost none, which is how the dump-line guard tells them apart.
_FUNCTION_WORD_TEXT = (
    "the a an and or but to of in on for with that this these those which when "
    "where is are was be been as by from it its not no than then so if into at "
    "about must should would can may each every any all we you they their our "
    "has have per"
)
_PROSE_FUNCTION_WORDS = frozenset(_FUNCTION_WORD_TEXT.split())


def _function_word_count(line: str) -> int:
    """How many connective English words appear in the line."""
    return len(set(re.findall(r"[a-z]+", line.lower())) & _PROSE_FUNCTION_WORDS)


def _is_dump_line(line: str) -> bool:
    """True when a spec line reads as a pasted token list rather than prose intent."""
    return (
        len(_tokenize(line)) >= _DUMP_LINE_MIN_TOKENS
        and _function_word_count(line) <= _DUMP_LINE_MAX_FUNCTION_WORDS
    )


def _spec_vocabulary(spec_text: str) -> set:
    """Intent vocabulary, ignoring pasted token-list lines so padding cannot lower drift."""
    # A dumped token list adds no vocabulary here, so it cannot silence the gate.
    prose = "\n".join(line for line in spec_text.splitlines() if not _is_dump_line(line))
    return _tokenize(prose)


def _map_drift_score(raw: float) -> float:
    """Map a raw token-divergence ratio [0, 1] to the dashboard range [0.001, 0.014].

    Breakpoints keep the sovereign/monitoring/critical zones proportional to DRIFT_THRESHOLD.
    """
    raw = max(0.0, min(1.0, raw))
    if raw < _SOVEREIGN_ZONE_MAX:  # sovereign zone
        return round(0.001 + (raw / _SOVEREIGN_ZONE_MAX) * 0.003, 4)
    elif raw < _MONITORING_ZONE_MAX:  # monitoring zone
        t = (raw - _SOVEREIGN_ZONE_MAX) / 0.27
        return round(0.004 + t * 0.0035, 4)
    else:  # critical zone
        t = (raw - _MONITORING_ZONE_MAX) / 0.28
        return round(DRIFT_THRESHOLD + t * 0.0065, 4)


def _score_diff_locally(diff: str, spec_text: str) -> float:
    """Semantic drift score from diff tokens missing from the spec vocabulary.

    The fraction of meaningful diff tokens absent from the spec-file vocabulary,
    mapped to the dashboard range.
    """
    added = "\n".join(
        line[1:]
        for line in diff.splitlines()
        if line.startswith("+") and not line.startswith("+++")
    )
    diff_tokens = _tokenize(added)
    if len(diff_tokens) < _MIN_DIFF_TOKENS:
        return 0.0012

    spec_tokens = _tokenize(spec_text)
    if not spec_tokens:
        return 0.005

    unknown = diff_tokens - spec_tokens
    raw = len(unknown) / len(diff_tokens)
    return _map_drift_score(raw)


def _production_raw(diff: str, spec_text: str) -> float | None:
    """Share of the added lines' domain tokens absent from the intent vocabulary.

    None when the diff is too small to score or the intent vocabulary is empty.
    """
    added = "\n".join(
        line[1:]
        for line in diff.splitlines()
        if line.startswith("+") and not line.startswith("+++")
    )
    diff_tokens = _tokenize(added)
    if len(diff_tokens) < _MIN_DIFF_TOKENS:
        return None
    spec_tokens = _spec_vocabulary(spec_text)
    if not spec_tokens:
        return None
    return len(diff_tokens - spec_tokens) / len(diff_tokens)


def _score_diff_locally_production(diff: str, spec_text: str) -> float:
    """Production drift score: a change's lexical novelty against the intent specs.

    raw 0 (nothing new) maps to _SCORE_FLOOR and raw 1 (all new) to
    _SCORE_CEILING. The gate fires above DRIFT_THRESHOLD, which the mapping places
    at _DRIFT_FIRE_BREAKPOINT of novelty, not at half: real diffs are mostly
    unfamiliar vocabulary even when they follow the intent. See EVAL.md.
    """
    raw = _production_raw(diff, spec_text)
    if raw is None:
        return 0.0012
    if raw < _DRIFT_FIRE_BREAKPOINT:
        below = raw / _DRIFT_FIRE_BREAKPOINT
        return round(_SCORE_FLOOR + below * (DRIFT_THRESHOLD - _SCORE_FLOOR), 4)
    above = (raw - _DRIFT_FIRE_BREAKPOINT) / (1.0 - _DRIFT_FIRE_BREAKPOINT)
    return round(DRIFT_THRESHOLD + above * (_SCORE_CEILING - DRIFT_THRESHOLD), 4)


def _score_diff_bedrock(diff: str, specs: dict) -> float | None:
    """Nova Lite semantic scorer for production. Returns None on any failure."""
    try:
        import boto3

        region = os.environ.get("AWS_REGION", "eu-central-1")
        client = boto3.client("bedrock-runtime", region_name=region)
        spec_summary = "\n\n".join(f"## {k}\n{v[:400]}" for k, v in list(specs.items())[:3])
        prompt = (
            "You are an architectural compliance analyzer. "
            "Reply with ONLY a decimal number 0.0 to 1.0 representing how much "
            "the code change below DEVIATES from the specifications. "
            "0.0 = perfectly aligned. 1.0 = complete violation.\n\n"
            f"SPECIFICATIONS:\n{spec_summary[:1200]}\n\n"
            f"GIT DIFF:\n{diff[:800]}\n\nDrift score:"
        )
        resp = client.invoke_model(
            modelId="amazon.nova-lite-v1:0",
            body=json.dumps({"messages": [{"role": "user", "content": prompt}], "max_tokens": 8}),
        )
        text = json.loads(resp["body"].read())["output"]["message"]["content"][0]["text"]
        match = re.search(r"[01]?\.?\d+", text.strip())
        if not match:
            return None
        raw = max(0.0, min(1.0, float(match.group())))
        return _map_drift_score(raw)
    except Exception:  # noqa: BLE001  boto3 / model failures must not crash the gate
        return None


def _get_sample_diff() -> str:
    """Return the next sample diff in the cycle."""
    try:
        files = sorted(f for f in os.listdir(_SAMPLE_DIFFS_DIR) if f.endswith(".diff"))
        if not files:
            return ""
        idx = _diff_state["sample_index"] % len(files)
        fname = files[idx]
        _diff_state["last_diff_name"] = fname
        with open(os.path.join(_SAMPLE_DIFFS_DIR, fname)) as fh:
            return fh.read()
    except OSError:
        return ""


def _read_git_diff() -> str:
    """Read the latest commit diff from the real repository."""
    try:
        r = subprocess.run(
            [  # noqa: S607  git resolved from PATH
                "git",
                "diff",
                "HEAD~1",
                "HEAD",
                "--unified=3",
                "--no-color",
                "--",
                "*.py",
                "*.ts",
                "*.tsx",
            ],
            capture_output=True,
            text=True,
            cwd=_REPO_ROOT,
            timeout=10,
        )
        diff = r.stdout.strip()
        if not diff:
            r = subprocess.run(
                ["git", "diff", "--cached", "--unified=3", "--no-color"],  # noqa: S607  git resolved from PATH
                capture_output=True,
                text=True,
                cwd=_REPO_ROOT,
                timeout=10,
            )
            diff = r.stdout.strip()
        return diff
    except (OSError, subprocess.SubprocessError):
        return ""


def _rearm_demo_gate() -> None:
    """Return the demo to its opening state so the next visitor sees the cycle."""
    _demo_state["gate_status"] = "CLEAR"
    _demo_state["gate_justification"] = None
    _demo_state["gate_decision"] = None
    _demo_state["gate_reasoning"] = None
    _demo_cycle["resolving_polls"] = 0
    _diff_state["sample_index"] = 0


def _compute_drift() -> tuple[float, str]:  # noqa: C901, PLR0912  gate state machine; see DECISIONS.md
    """Compute a semantic drift score from the current diff and derive the gate status.

    In DEMO_MODE it cycles through pre-crafted sample diffs and scores them
    locally. In production it reads the real git diff and scores with Nova Lite
    (Bedrock), falling back to the local scorer when Bedrock is unavailable.
    """
    gate = _demo_state["gate_status"]

    # Pause diff advancement while gate is awaiting human action
    if gate not in ("TRIGGERED", "PENDING"):
        _diff_state["sample_index"] += 1

    diff = _get_sample_diff() if DEMO_MODE else _read_git_diff()

    specs = _load_spec_intent()
    spec_text = " ".join(specs.values())

    if not specs and not _diff_state.get("spec_vault_warned"):
        _diff_state["spec_vault_warned"] = True
        logger.error(
            "spec vault not found. Drift cannot be assessed and every diff will "
            "score the same. Searched: %s",
            ", ".join(_spec_vault_candidates()),
        )

    score: float | None = None
    if not DEMO_MODE:
        score = _score_diff_bedrock(diff, specs)
    if score is None:
        if diff:
            scorer = _score_diff_locally if DEMO_MODE else _score_diff_locally_production
            score = scorer(diff, spec_text)
        else:
            score = 0.0012

    _diff_state["last_score"] = score

    # Gate trigger: first time score strictly exceeds threshold
    if score > DRIFT_THRESHOLD and gate == "CLEAR":
        _demo_state["gate_status"] = "TRIGGERED"
        _demo_cycle["resolving_polls"] = 0
        gate = "TRIGGERED"

    # Derive status label
    if gate == "TRIGGERED":
        return score, "CRITICAL_DRIFT"
    if gate == "PENDING":
        return score, "GATE_PENDING"
    if gate == "RESOLVED":
        if not DEMO_MODE and score <= DRIFT_THRESHOLD:
            # Production: gate re-arms after drift drops back below threshold
            _demo_state["gate_status"] = "CLEAR"
            gate = "CLEAR"
        else:
            if DEMO_MODE:
                # Hold the resolved state long enough to be read, then re-arm.
                _demo_cycle["resolving_polls"] += 1
                if _demo_cycle["resolving_polls"] >= DEMO_REARM_POLLS:
                    _rearm_demo_gate()
            return min(score, DRIFT_THRESHOLD * 0.45), "RESOLVING"
    if score > DRIFT_THRESHOLD:
        return score, "CRITICAL_DRIFT"
    if score >= DRIFT_THRESHOLD * 0.55:
        return score, "MONITORING"
    return score, "SOVEREIGN"


# Helpers


def get_vault_path() -> str:
    """Path to the local audit file under the repo .kiro/audit directory."""
    root = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(root, "..", ".kiro", "audit", "last_sync.audit")


def _load_tech_md() -> str:
    path = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", ".kiro", "steering", "tech.md"
    )
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return ""


_SPEC_FILES = ["governance.md", "tech.md", "product.md", "human-intent-specs.md", "spec.json"]


def _spec_vault_candidates() -> list:
    """Every place the spec vault may live, most specific first.

    The vault is the repo-root .kiro/steering/ directory, but a deployment that
    builds or mounts only backend/ never sees it. backend/spec_vault/ is a
    committed mirror for exactly that case, and SPEC_VAULT_DIR overrides both.
    """
    candidates = []
    env_dir = os.environ.get("SPEC_VAULT_DIR", "").strip()
    if env_dir:
        candidates.append(env_dir)
    candidates.append(os.path.join(_BACKEND_DIR, "spec_vault"))
    # Walk up from the backend directory looking for .kiro/steering.
    here = _BACKEND_DIR
    for _ in range(4):
        candidates.append(os.path.join(here, ".kiro", "steering"))
        here = os.path.dirname(here)
    candidates.append(os.path.join(os.getcwd(), ".kiro", "steering"))
    return candidates


def _load_spec_intent() -> dict:
    """Load the human intent specs the Warden scores every diff against.

    Returns the first candidate directory that yields at least one file. An
    empty result means drift cannot be assessed at all, which callers must
    treat as a fault rather than as a low drift score.
    """
    for directory in _spec_vault_candidates():
        specs: dict = {}
        for fname in _SPEC_FILES:
            path = os.path.join(directory, fname)
            if os.path.exists(path):
                try:
                    with open(path) as f:
                        specs[fname] = f.read()
                except OSError:
                    continue
        if specs:
            _diff_state["spec_vault_dir"] = directory
            return specs

    _diff_state["spec_vault_dir"] = ""
    return {}


def _write_dynamo_audit(record: dict) -> None:
    """Article 12: persist audit record to DynamoDB with TTL-based retention."""
    if DEMO_MODE or not DYNAMODB_TABLE_NAME:
        return
    try:
        import boto3

        ttl = int(datetime.utcnow().timestamp()) + AUDIT_RETENTION_DAYS * 86400
        region = os.environ.get("AWS_REGION", "eu-central-1")
        dynamodb = boto3.resource("dynamodb", region_name=region)
        table = dynamodb.Table(DYNAMODB_TABLE_NAME)
        table.put_item(Item={**record, "ttl": ttl})
    except Exception as exc:  # noqa: BLE001, AIT009  optional audit persistence must not fail the request
        logger.error("DynamoDB write failed: %s", exc)


def _bedrock_analyze(drift_value: float, justification: str) -> dict:
    """Score a justification with AWS Bedrock, or a pre-scripted demo response.

    In DEMO_MODE it returns a realistic pre-scripted Bedrock Nova Pro response.
    In production it calls AWS Bedrock with the real model.
    """
    run_hash = hashlib.sha256(
        f"{drift_value}{justification}{datetime.utcnow().isoformat()}".encode()
    ).hexdigest()[:16]

    if DEMO_MODE:
        # Demo evaluator: no model is called. It approves any justification longer
        # than _DEMO_MIN_JUSTIFICATION_LEN characters so the demo flow works without
        # API keys. Real scoring needs WARDEN_LLM (see README) or production mode.
        approved = len(justification.strip()) > _DEMO_MIN_JUSTIFICATION_LEN
        decision = "APPROVED" if approved else "REJECTED"
        outcome = (
            "Drift acknowledged; decision and justification logged."
            if approved
            else "Justification too short; drift not accepted."
        )
        reasoning = (
            f"WARDEN ANALYSIS (DEMO_MODE: simulated evaluator, no model called)\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"Drift Value Detected:  {drift_value:.4f}\n"
            f"Gate Threshold:        {DRIFT_THRESHOLD}\n"
            f"Excess Delta:          {drift_value - DRIFT_THRESHOLD:+.4f}\n\n"
            f'Justification Received:\n  "{justification[:200]}"\n\n'
            f"Demo rule: justifications longer than 20 characters are approved.\n"
            f"Set WARDEN_LLM to have a language model score the justification.\n\n"
            f"Verification Hash:      {run_hash}\n\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"WARDEN DECISION: {decision}\n"
            f"{outcome}"
        )
        return {
            "model": "simulated (DEMO_MODE)",
            "reasoning_trace": reasoning,
            "approved": approved,
            "hash": run_hash,
        }

    # Production path: real AWS Bedrock call.
    try:
        import boto3  # type: ignore

        region = os.environ.get("AWS_REGION", "eu-central-1")
        client = boto3.client("bedrock-runtime", region_name=region)
        prompt = (
            f"You are the Spec-Drift Chronometer Warden AI. A spec-drift of "
            f"{drift_value:.4f} has been detected (threshold: {DRIFT_THRESHOLD}). "
            f"The developer submitted this justification:\n\n"
            f'"{justification}"\n\n'
            f"Analyze whether this justification satisfies EU AI Act Article 14 "
            f"(Human Oversight) and this project's sovereign governance rules. "
            f"Begin your reply with APPROVED or REJECTED, "
            f"then provide a structured reasoning trace."
        )
        response = client.invoke_model(
            modelId="amazon.nova-pro-v1:0",
            body=json.dumps({"messages": [{"role": "user", "content": prompt}], "max_tokens": 512}),
        )
        text = json.loads(response["body"].read())["output"]["message"]["content"][0]["text"]
        approved = text.strip().upper().startswith("APPROVED")
        return {
            "model": "amazon.nova-pro-v1:0",
            "reasoning_trace": text,
            "approved": approved,
            "hash": run_hash,
        }
    except Exception as exc:  # noqa: BLE001  any boto3/credential failure returns a readable error
        return {
            "model": "amazon.nova-pro-v1:0",
            "reasoning_trace": (
                f"ERROR: Could not reach AWS Bedrock.\n{exc}\n\n"
                "Ensure AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, and AWS_REGION are set, "
                "or set DEMO_MODE=true to run without credentials."
            ),
            "approved": False,
            "hash": "",
        }


# Real-LLM gate evaluator: activated only when the WARDEN_LLM env var is set.


def _warden_llm_analyze(  # noqa: C901, PLR0911, PLR0915  one branch per provider; see DECISIONS.md
    warden_llm: str, drift_value: float, justification: str
) -> dict:
    """Route gate evaluation to Gemini, HuggingFace or Mistral when WARDEN_LLM is set."""
    run_hash = hashlib.sha256(
        f"{drift_value}{justification}{datetime.utcnow().isoformat()}".encode()
    ).hexdigest()[:16]

    tech_md = _load_tech_md()
    prompt = (
        f"You are evaluating a governance justification for an AI system code change. "
        f"The system has detected specification drift with a drift score of {drift_value}. "
        f"The human submitted this justification: {justification}. "
        f"The relevant specification is: {tech_md}. "
        f"Evaluate whether this justification is adequate for the detected drift. "
        f"Return only a valid JSON object with exactly these fields: "
        f"score (integer 0 to 100 where 0 is completely inadequate and 100 is perfectly adequate), "
        f"decision (string, either APPROVED or REJECTED, use APPROVED for scores above 70), "
        f"reasoning (string, 2 to 3 sentences explaining the score). "
        f"Return only the JSON object, no other text."
    )

    def _build_trace(model_name: str, score: int, decision: str, reasoning: str) -> str:
        return (
            f"WARDEN ANALYSIS ({model_name})\n"
            f"{'━' * 60}\n\n"
            f"Drift Value Detected:   {drift_value:.4f}\n"
            f"Intent Alignment Score: {score}/100\n"
            f"Model Fingerprint:      {model_name}\n"
            f"Verification Hash:      {run_hash}\n\n"
            f"Reasoning:\n{reasoning}\n\n"
            f"{'━' * 60}\n"
            f"WARDEN DECISION: {decision}\n"
        )

    if warden_llm == "gemini":
        gemini_key = os.environ.get("GEMINI_API_KEY")
        if not gemini_key:
            return {"http_error": "GEMINI_API_KEY environment variable not set"}
        try:
            import google.generativeai as genai  # type: ignore

            genai.configure(api_key=gemini_key)
            generative_model = genai.GenerativeModel("gemini-1.5-flash")
            response = generative_model.generate_content(prompt)
            raw = response.text.strip()
            raw = re.sub(r"^```[a-z]*\n?", "", raw)
            raw = re.sub(r"\n?```$", "", raw.strip())
            parsed = json.loads(raw)
            score = int(parsed["score"])
            decision = str(parsed["decision"]).upper()
            reasoning = str(parsed["reasoning"])
            return {
                "approved": decision == "APPROVED",
                "reasoning_trace": _build_trace("gemini-1.5-flash", score, decision, reasoning),
                "model": "gemini-1.5-flash",
                "hash": run_hash,
                "score": score,
            }
        except Exception as exc:  # noqa: BLE001  SDK/parse failure falls back to a rejection
            fallback_msg = f"Response parsing failed: {str(exc)[:200]}"
            logger.error("Gemini error: %s", exc)
            return {
                "approved": False,
                "reasoning_trace": _build_trace("gemini-1.5-flash", 0, "REJECTED", fallback_msg),
                "model": "gemini-1.5-flash",
                "hash": run_hash,
                "score": 0,
            }

    elif warden_llm == "huggingface":
        hf_key = os.environ.get("HF_API_KEY")
        if not hf_key:
            return {"http_error": "HF_API_KEY environment variable not set"}
        import requests as _req  # type: ignore

        hf_model = "meta-llama/Llama-3.1-8B-Instruct:auto"
        hf_url = "https://router.huggingface.co/v1/chat/completions"
        headers = {"Authorization": f"Bearer {hf_key}", "Content-Type": "application/json"}
        payload = {
            "model": hf_model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 512,
        }
        raw_text = ""

        def _parse_hf(resp_json: object) -> dict:
            if isinstance(resp_json, dict) and "choices" in resp_json:
                text = resp_json["choices"][0]["message"]["content"]
            elif isinstance(resp_json, list) and resp_json:
                text = resp_json[0].get("generated_text", "")
            else:
                text = str(resp_json)
            match = re.search(r"\{.*?\}", text, re.DOTALL)
            return json.loads(match.group() if match else text)

        try:
            resp = _req.post(hf_url, headers=headers, json=payload, timeout=60)  # type: ignore[arg-type]
            raw_text = resp.text[:200]
            if resp.status_code == _HTTP_SERVICE_UNAVAILABLE:
                time.sleep(20)
                resp = _req.post(hf_url, headers=headers, json=payload, timeout=60)  # type: ignore[arg-type]
                raw_text = resp.text[:200]
            resp.raise_for_status()
            parsed = _parse_hf(resp.json())
            score = int(parsed["score"])
            decision = str(parsed["decision"]).upper()
            reasoning = str(parsed["reasoning"])
            return {
                "approved": decision == "APPROVED",
                "reasoning_trace": _build_trace(hf_model, score, decision, reasoning),
                "model": hf_model,
                "hash": run_hash,
                "score": score,
            }
        except (json.JSONDecodeError, KeyError) as exc:
            logger.warning("HuggingFace parse warning: %s", exc)
            fallback_msg = f"Response parsing failed: {raw_text}"
            return {
                "approved": False,
                "reasoning_trace": _build_trace(hf_model, 0, "REJECTED", fallback_msg),
                "model": hf_model,
                "hash": run_hash,
                "score": 0,
            }
        except Exception as exc:  # noqa: BLE001  network/SDK failure falls back to a rejection
            fallback_msg = f"Response parsing failed: {raw_text or str(exc)[:200]}"
            logger.error("HuggingFace error: %s", exc)
            return {
                "approved": False,
                "reasoning_trace": _build_trace(hf_model, 0, "REJECTED", fallback_msg),
                "model": hf_model,
                "hash": run_hash,
                "score": 0,
            }

    elif warden_llm == "mistral":
        mistral_key = os.environ.get("MISTRAL_API_KEY")
        if not mistral_key:
            return {"http_error": "MISTRAL_API_KEY environment variable not set"}
        import requests as _req  # type: ignore

        mistral_model = "mistral-small-2506"
        mistral_url = "https://api.mistral.ai/v1/chat/completions"
        headers = {"Authorization": f"Bearer {mistral_key}", "Content-Type": "application/json"}
        payload = {
            "model": mistral_model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 512,
            "temperature": 0,
        }
        raw_text = ""

        def _parse_mistral(resp_json: object) -> dict:
            if isinstance(resp_json, dict) and "choices" in resp_json:
                text = resp_json["choices"][0]["message"]["content"]
            else:
                text = str(resp_json)
            match = re.search(r"\{.*?\}", text, re.DOTALL)
            return json.loads(match.group() if match else text)

        try:
            resp = _req.post(mistral_url, headers=headers, json=payload, timeout=60)  # type: ignore[arg-type]
            raw_text = resp.text[:200]
            resp.raise_for_status()
            parsed = _parse_mistral(resp.json())
            score = int(parsed["score"])
            decision = str(parsed["decision"]).upper()
            reasoning = str(parsed["reasoning"])
            return {
                "approved": decision == "APPROVED",
                "reasoning_trace": _build_trace(mistral_model, score, decision, reasoning),
                "model": mistral_model,
                "hash": run_hash,
                "score": score,
            }
        except (json.JSONDecodeError, KeyError) as exc:
            logger.warning("Mistral parse warning: %s", exc)
            fallback_msg = f"Response parsing failed: {raw_text}"
            return {
                "approved": False,
                "reasoning_trace": _build_trace(mistral_model, 0, "REJECTED", fallback_msg),
                "model": mistral_model,
                "hash": run_hash,
                "score": 0,
            }
        except Exception as exc:  # noqa: BLE001  network/SDK failure falls back to a rejection
            fallback_msg = f"Response parsing failed: {raw_text or str(exc)[:200]}"
            logger.error("Mistral error: %s", exc)
            return {
                "approved": False,
                "reasoning_trace": _build_trace(mistral_model, 0, "REJECTED", fallback_msg),
                "model": mistral_model,
                "hash": run_hash,
                "score": 0,
            }

    return {
        "http_error": (
            f"Unknown WARDEN_LLM value: '{warden_llm}'. "
            "Supported: 'gemini', 'huggingface', 'mistral'"
        )
    }


# Routes


@app.get("/drift")
async def get_drift() -> dict:
    """Current drift score, derived status, threshold and gate state."""
    drift_val, status = _compute_drift()
    return {
        "drift": drift_val,
        "status": status,
        "threshold": DRIFT_THRESHOLD,
        "gate": _demo_state["gate_status"],
        "demo_mode": DEMO_MODE,
        "spec_vault": "OK" if _diff_state.get("spec_vault_dir") else "UNAVAILABLE",
    }


@app.get("/specs")
async def get_specs() -> dict:
    """The human-intent spec files currently loaded from the vault."""
    return {"specs": _load_spec_intent()}


@app.get("/gate/status")
async def gate_status() -> dict:
    """Current justification-gate state, decision and reasoning."""
    return {
        "status": _demo_state["gate_status"],
        "justification": _demo_state["gate_justification"],
        "decision": _demo_state["gate_decision"],
        "reasoning": _demo_state["gate_reasoning"],
    }


@app.post("/gate/submit", response_model=None)
async def gate_submit(request: Request) -> dict | JSONResponse:
    """Record a human justification and return the gate decision."""
    body = await request.json()
    justification = body.get("justification", "").strip()
    drift_value = float(body.get("drift_value", 0.0095))

    if not justification:
        return {"error": "Justification cannot be empty."}

    warden_llm = os.environ.get("WARDEN_LLM", "").strip().lower()
    llm_override = None
    llm_score = None
    if warden_llm:
        llm_override = _warden_llm_analyze(warden_llm, drift_value, justification)
        if "http_error" in llm_override:
            return JSONResponse(status_code=500, content={"error": llm_override["http_error"]})
        llm_score = llm_override.get("score")

    _demo_state["gate_justification"] = justification
    _demo_state["gate_status"] = "PENDING"

    analysis = (
        llm_override if llm_override is not None else _bedrock_analyze(drift_value, justification)
    )

    _demo_state["gate_decision"] = "APPROVED" if analysis["approved"] else "REJECTED"
    _demo_state["gate_reasoning"] = analysis["reasoning_trace"]
    _demo_state["gate_status"] = "RESOLVED"

    audit_path = get_vault_path()
    os.makedirs(os.path.dirname(audit_path), exist_ok=True)
    event_id = str(uuid.uuid4())
    timestamp = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC")
    with open(audit_path, "a", encoding="utf-8") as f:
        # The "--- JUSTIFICATION GATE LOG" marker is parsed by build_audit_report
        # to preserve earlier records, so its text must not change.
        f.write(f"\n--- JUSTIFICATION GATE LOG [{timestamp}] ---\n")  # noqa: AIT031
        f.write(f"Drift Value:      {drift_value}\n")
        f.write(f"Justification:    {justification}\n")
        f.write(f"Warden Decision:  {_demo_state['gate_decision']}\n")
        f.write(f"Model:            {analysis['model']}\n")
        f.write(f"Reasoning Trace:\n{analysis['reasoning_trace']}\n")
        f.write(f"Verification Hash: {analysis['hash']}\n")
        f.write(f"{'─' * 60}\n")

    # Article 12: persist to DynamoDB in production for a durable audit trail.
    _write_dynamo_audit(
        {
            "event_id": event_id,
            "event_type": "JUSTIFICATION_GATE",
            "timestamp": timestamp,
            "drift_value": str(drift_value),
            "justification": justification,
            "decision": _demo_state["gate_decision"],
            "model": analysis["model"],
            "verification_hash": analysis["hash"],
        }
    )

    response = {
        "decision": _demo_state["gate_decision"],
        "reasoning_trace": analysis["reasoning_trace"],
        "model": analysis["model"],
        "verification_hash": analysis["hash"],
    }
    if llm_score is not None:
        response["score"] = llm_score
    return response


def spec_fingerprint(specs: dict) -> str:
    """SHA-256 over the loaded intent files (name + content, sorted by name).

    Any edit to any intent file changes this value, so two audit reports with
    the same fingerprint were produced against the same intent.
    """
    h = hashlib.sha256()
    for name in sorted(specs):
        h.update(name.encode("utf-8"))
        h.update(b"\0")
        h.update(specs[name].encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()


def _active_spec_params(specs: dict) -> dict:
    """Read control parameters from spec.json if present; empty dict otherwise."""
    try:
        return json.loads(specs.get("spec.json", "")).get("control_parameters", {})
    except (ValueError, AttributeError):
        return {}


def build_audit_report() -> str:
    """Plain-text audit report built only from values the system actually holds.

    It records what happened (drift, threshold, gate state, decision, intent
    fingerprint). It deliberately makes no compliance claim: whether a system
    meets the EU AI Act depends on far more than this component.
    """
    specs = _load_spec_intent()
    params = _active_spec_params(specs)
    now = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC")
    drift_val = _diff_state["last_score"]
    fingerprint = spec_fingerprint(specs) if specs else "UNAVAILABLE (intent files not found)"

    lines = [
        "SPEC-DRIFT CHRONOMETER - AUDIT REPORT",
        "=" * 62,
        f"Generated:            {now}",
        f"Mode:                 {'DEMO_MODE (sample diffs)' if DEMO_MODE else 'PRODUCTION'}",
        f"Drift index (last):   {drift_val:.4f}",
        f"Gate threshold:       {DRIFT_THRESHOLD}",
        f"Gate status:          {_demo_state['gate_status']}",
        "",
        "-- INTENT FILES " + "-" * 46,
        f"Files loaded:         {', '.join(sorted(specs)) if specs else 'none'}",
        f"Intent fingerprint:   {fingerprint}",
    ]
    if params:
        lines.append("Parameters in spec.json:")
        for key, val in params.items():
            lines.append(f"  {key}: {val}")
    lines += [
        "",
        "-- WHAT THIS REPORT SUPPORTS " + "-" * 33,
        "EU AI Act Art. 12 (record-keeping): this report and the gate log",
        "  record drift, threshold, decision and justification with timestamps.",
        "EU AI Act Art. 14 (human oversight): the gate blocks execution above",
        "  the threshold until a person submits a justification.",
        "This is a technical record. It is not a compliance certificate.",
        "",
    ]
    if _demo_state["gate_decision"]:
        lines += [
            "-- LAST JUSTIFICATION GATE DECISION " + "-" * 26,
            f"Decision:             {_demo_state['gate_decision']}",
            f"Justification:        {_demo_state['gate_justification']}",
            "",
        ]
    lines.append("=" * 62)
    return "\n".join(lines) + "\n"


@app.post("/audit")
async def run_audit() -> dict:
    """Regenerate the audit report, preserving earlier gate records."""
    audit_path = get_vault_path()
    os.makedirs(os.path.dirname(audit_path), exist_ok=True)
    report = build_audit_report()

    # Keep every gate decision already logged: regenerating the report must
    # never erase earlier records (Art. 12 record-keeping).
    gate_log = ""
    if os.path.exists(audit_path):
        with open(audit_path, encoding="utf-8") as f:
            existing = f.read()
        marker = existing.find("--- JUSTIFICATION GATE LOG")
        if marker != -1:
            gate_log = "\n" + existing[marker:]

    with open(audit_path, "w", encoding="utf-8") as f:
        f.write(report + gate_log)

    return {"status": "success", "message": "Audit trail generated.", "path": audit_path}


@app.get("/download-audit", response_model=None)
async def serve_audit() -> FileResponse | dict:
    """Serve the audit report file for download, if one has been generated."""
    audit_path = get_vault_path()
    if os.path.exists(audit_path):
        return FileResponse(audit_path, filename="spec_drift_audit_trail.txt")
    return {"error": "No audit found. Click 'Run Audit' first."}


@app.delete("/audit/erase")
async def erase_audit() -> dict:
    """Erase stored justification text and audit records (GDPR Article 17).

    Clears the local audit file, in-memory state and, in production, DynamoDB.
    """
    erased = []

    # Clear local audit file
    audit_path = get_vault_path()
    if os.path.exists(audit_path):
        os.remove(audit_path)
        erased.append("local_audit_file")

    # Clear in-memory justification text (the only personal data held in memory)
    _demo_state["gate_justification"] = None
    _demo_state["gate_decision"] = None
    _demo_state["gate_reasoning"] = None
    erased.append("in_memory_state")

    # Delete from DynamoDB in production
    if not DEMO_MODE and DYNAMODB_TABLE_NAME:
        try:
            import boto3

            region = os.environ.get("AWS_REGION", "eu-central-1")
            dynamodb = boto3.resource("dynamodb", region_name=region)
            table = dynamodb.Table(DYNAMODB_TABLE_NAME)
            scan = table.scan(ProjectionExpression="event_id")
            with table.batch_writer() as batch:
                for item in scan.get("Items", []):
                    batch.delete_item(Key={"event_id": item["event_id"]})
            erased.append("dynamodb_records")
        except Exception as exc:  # noqa: BLE001, AIT009  optional erase path must not fail the request
            logger.error("DynamoDB erase failed: %s", exc)

    return {
        "status": "erased",
        "erased": erased,
        "timestamp": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC"),
        "note": "All justification text and audit records erased per GDPR Article 17.",
    }


handler = Mangum(app)  # noqa: AIT008  name required by the AWS Lambda / Mangum entrypoint

if __name__ == "__main__":
    import uvicorn

    mode = "ON" if DEMO_MODE else "OFF"
    print(f"[Warden] Starting. DEMO_MODE={mode} threshold={DRIFT_THRESHOLD}")  # noqa: T201  CLI startup banner
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)  # noqa: S104  dev server only
