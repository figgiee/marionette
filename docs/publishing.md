# Publish a release

This page shows how to publish marionette-mcp to PyPI. A release is built and uploaded by
`.github/workflows/release.yml` when you push a `v*` tag. The workflow uses PyPI Trusted
Publishing: GitHub proves its identity to PyPI for that one run, so no API token is stored
anywhere.

## Before the first release

Do this once. Until it is done, the `pypi-publish` job fails and nothing is uploaded; the
GitHub release is still created.

1. Sign in to <https://pypi.org> and open **Publishing** in your account settings.
2. Add a pending trusted publisher with these values:

   | Field | Value |
   |---|---|
   | PyPI project name | `marionette-mcp` |
   | Owner | `figgiee` |
   | Repository name | `marionette` |
   | Workflow name | `release.yml` |
   | Environment name | `pypi` |

3. In the GitHub repository, open **Settings → Environments** and create an environment
   named `pypi`. To approve each upload by hand, add yourself as a required reviewer.

The pending publisher reserves nothing until the first upload. If someone else registers
`marionette-mcp` first, the upload fails and you need another name.

## Release a version

1. Set the version in `src/marionette_mcp/__init__.py` (`__version__`); the build reads
   it from there. Set the same version twice in `server.json`. A test fails if they differ.
2. In `CHANGELOG.md`, rename `## [Unreleased]` to `## [<version>] — <date>` and start a new
   empty `## [Unreleased]` above it. The GitHub release notes are that section.
3. Check the build locally:

   ```bash
   python -m pip install -e ".[dev]"
   python -m build --wheel --sdist
   python -m twine check --strict dist/*
   python scripts/check_dist.py dist --tag v<version>
   ```

4. Merge to `main`, then tag and push:

   ```bash
   git tag v<version>
   git push origin v<version>
   ```

The workflow runs the tests, builds the wheel and sdist, runs the same checks as step 3,
uploads to PyPI and attaches both files to a GitHub release.

## What the checks cover

`twine check --strict` validates the metadata and that the README renders on PyPI.

`scripts/check_dist.py` validates the contents:

- one wheel and one sdist, both at the package's version, and that version matches the tag;
- the wheel contains the files the server needs at run time: the in-app runtime, the
  knowledge pages, the rig data and the `poppet_mcp` compatibility package;
- no file in either archive names a home directory (`C:\Users\<name>`, `/home/<name>`);
- the README inside the wheel carries the registry's `mcp-name` marker, and `server.json`
  is at the same version;
- the sdist is under 2 MB and leaves out `docs/proof`, `docs/research` and
  `docs/verification`.

CI runs the build and both checks on every push (the `package` job), then installs the
wheel into a clean environment and starts the server from it.

## Verify a release

```bash
gh release view v<version> -R figgiee/marionette
pip install --dry-run marionette-mcp==<version>
```

## List the release in the MCP registry

The registry entry is `server.json` at the repository root. The registry verifies that
you own the PyPI package by finding `mcp-name: io.github.figgiee/marionette` in the
package's README on PyPI, so publish to PyPI first. Then follow the registry's
[publishing guide](https://github.com/modelcontextprotocol/registry/blob/main/docs/modelcontextprotocol-io/quickstart.mdx)
with this file. The registry is in preview and its format can change.

## If a release fails

| Symptom | Cause | Fix |
|---|---|---|
| `pypi-publish` fails with `invalid-publisher` | The trusted publisher's fields do not match the workflow | Compare the five values above with the publisher on PyPI, then re-run the job |
| `check_dist.py` reports `tag v… does not match the package version` | `__version__` was not updated before tagging | Delete the tag, fix the version, tag again |
| `pypi-publish` fails with `File already exists` | That version is already on PyPI; PyPI never accepts the same version twice | Release the next version |

To re-run only the failed job:

```bash
gh run list -R figgiee/marionette --workflow release.yml --limit 1
gh run rerun <run-id> --failed -R figgiee/marionette
```

## Publish by hand

Use this only when GitHub Actions is unavailable. It needs a PyPI API token.

```bash
python -m build --wheel --sdist
python scripts/check_dist.py dist
uv publish --token "$UV_PUBLISH_TOKEN" dist/*
```

`scripts/publish.sh` wraps the same steps with twine.
