The Warden may score the human justification with a local open model running on
the same host, for example through Ollama, so that no justification text leaves
the deployment. The local model returns an approval decision and a short
reasoning trace, which the gate logs like any other warden decision.
