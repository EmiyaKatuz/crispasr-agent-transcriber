# @emiyakatuz/crispasr-agent-transcriber

Cross-platform installer for the
[CrispASR Agent Transcriber](https://github.com/EmiyaKatuz/crispasr-agent-transcriber)
Codex plugin and MCP server.

```powershell
npx @emiyakatuz/crispasr-agent-transcriber@latest install
```

The installer downloads the matching GitHub Release and verifies its SHA-256
checksum against a digest embedded in the provenance-enabled npm package. It
then installs Python/MCP dependencies with `uv`, installs the best available
CrispASR binary (CUDA, then Vulkan, then CPU), and registers the plugin in the
Codex Personal marketplace.

Models are never downloaded during install/update. Run the explicit `models`
command to download the approved recommended bundle into the plugin's `models/`
directory.

## Commands

```powershell
npx @emiyakatuz/crispasr-agent-transcriber@latest install
npx @emiyakatuz/crispasr-agent-transcriber@latest models
npx @emiyakatuz/crispasr-agent-transcriber@latest update
npx @emiyakatuz/crispasr-agent-transcriber@latest doctor
npx @emiyakatuz/crispasr-agent-transcriber@latest --json doctor
npx @emiyakatuz/crispasr-agent-transcriber@latest uninstall
```

`uninstall` preserves local models, CrispASR binaries, and outputs. Add
`--purge-data` only when those files should also be removed.

Use `models --model-id english-q8` to choose a specific allowlisted quantization
instead of the default bundle. Use `models --dry-run --json` to inspect the
download plan without writing model files.

## Prerequisites

- Node.js 20 or newer
- [uv](https://docs.astral.sh/uv/)
- [ffmpeg](https://ffmpeg.org/)

Media remains local. This installer downloads code, CrispASR binaries, and only
explicitly requested allowlisted model files from the documented sources. It
never uploads media.
