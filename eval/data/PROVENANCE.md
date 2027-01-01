# Fixture provenance

Real, public commit diffs used by the evaluation. Each is an unmodified excerpt
of a public commit, kept only to measure the drift metric on real code. Source
projects keep their own licenses, named below.

## Off-domain (unrelated public projects)

| file | repo | commit | license |
|---|---|---|---|
| flask_49943b5a.diff | pallets/flask | [49943b5a94](https://github.com/pallets/flask/commit/49943b5a94413a530761350f04e896f76e8d620e) | BSD-3-Clause |
| requests_411597ae.diff | psf/requests | [411597aec6](https://github.com/psf/requests/commit/411597aec6a58dd07c89e27edfd3c092fc5a9cb8) | Apache-2.0 |
| requests_76dfda3d.diff | psf/requests | [76dfda3dbb](https://github.com/psf/requests/commit/76dfda3dbbe33933fa68700320ad889a3b97aa6a) | Apache-2.0 |
| numpy_3ca66c55.diff | numpy/numpy | [3ca66c55f0](https://github.com/numpy/numpy/commit/3ca66c55f06b79e7660a264d8976cff6b6d57e83) | BSD-3-Clause |
| numpy_df418582.diff | numpy/numpy | [df41858254](https://github.com/numpy/numpy/commit/df41858254b31d5a1db846067b93069c34fc5b10) | BSD-3-Clause |
| fastapi_c2bb4e6b.diff | tiangolo/fastapi | [c2bb4e6b03](https://github.com/tiangolo/fastapi/commit/c2bb4e6b03066c16e95ed2a342a36234a59b7ad2) | MIT |
| fastapi_3606e44c.diff | tiangolo/fastapi | [3606e44cb8](https://github.com/tiangolo/fastapi/commit/3606e44cb84bd7ab007a2cf389ef0df2d21ec590) | MIT |

## On-domain (this project, spec-drift_chronometer, Apache-2.0)

Real commits from this repository, exported from its own git history.

| file | commit |
|---|---|
| specdrift_3acf9aa9.diff | 3acf9aa9a9 |
| specdrift_7a92016e.diff | 7a92016e16 |
| specdrift_9da1e676.diff | 9da1e67695 |
| specdrift_a1c78f7b.diff | a1c78f7b09 |
| specdrift_e2e9dfa5.diff | e2e9dfa5eb |
| specdrift_ef36932e.diff | ef36932e6e |
