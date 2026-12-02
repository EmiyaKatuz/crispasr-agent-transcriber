# AI Agent Integrations

The portable integration surface is the MCP server. The Codex plugin bundles
that server together with a Codex Skill, while other agents can launch the
same server directly over MCP stdio.

## Requirements

- Python 3.11 or newer
- `uv` / `uvx`
- ffmpeg available in `PATH`
- Local CrispASR models

Media is processed locally. Model files are never included in the plugin or
uploaded to a remote service.

## Portable MCP command

Use the tagged GitHub release as the package source:

```powershell
uvx --from "crispasr-agent-transcriber[mcp] @ git+https://github.com/EmiyaKatuz/crispasr-agent-transcriber.git@v0.4.2" crispasr-agent-mcp
```

The process uses MCP stdio and stays running while the client is connected.

## Generic MCP configuration

Most MCP clients accept a server name plus `command`, `args`, and optional
environment variables:

```json
{
  "mcpServers": {
    "crispasr-agent-transcriber": {
      "command": "uvx",
      "args": [
        "--from",
        "crispasr-agent-transcriber[mcp] @ git+https://github.com/EmiyaKatuz/crispasr-agent-transcriber.git@v0.4.2",
        "crispasr-agent-mcp"
      ]
    }
  }
}
```

Clients that use a different outer key can reuse the same `command` and
`args` values.

## Codex CLI

```powershell
codex mcp add crispasr-agent-transcriber -- uvx --from "crispasr-agent-transcriber[mcp] @ git+https://github.com/EmiyaKatuz/crispasr-agent-transcriber.git@v0.4.2" crispasr-agent-mcp
```

The Codex plugin remains the preferred Codex installation because it also
provides the `crispasr-transcription` Skill and plugin UI metadata.

## Desktop agents

For Claude Desktop, Cursor, and other MCP-compatible desktop agents, add the
generic configuration to the client's MCP configuration file. Restart the
client after changing the configuration.

## Model paths

The MCP tools accept explicit local paths for:

- `model`: the selected transcription model
- `english_model`: the Cohere model selected after English detection
- `chinese_model`: the Qwen3-ASR model selected after Chinese detection
- `lid_model`: the FireRed language detection model used by `profile=auto`

Keep these files in a stable local directory. Do not place them inside a
temporary plugin cache because client updates may replace that cache.

The MCP server also exposes `crispasr_list_models`,
`crispasr_download_models`, and `crispasr_resolve_model_paths` so agents can
help users choose and install the approved local model bundle.

For video understanding, use `understand_video`. It returns a compact
`agent_payload` and writes a full transcript/keyframe manifest plus synchronized
JPEG screenshots under the selected output directory.

## Native executable configuration

Executable paths are operator-owned MCP server settings and are not accepted
as tool arguments. By default, the server resolves `crispasr` and `ffmpeg`
from absolute directories in the process startup `PATH`. Set `CRISPASR_BIN`
or `FFMPEG_BIN` in the MCP server's `env` configuration when an explicit
absolute executable path is required:

```json
{
  "env": {
    "CRISPASR_BIN": "/opt/crispasr/bin/crispasr",
    "FFMPEG_BIN": "/usr/bin/ffmpeg"
  }
}
```

The server snapshots these values before handling requests and resolves each
one to a canonical executable file when first needed.

## Compatibility contract

Other agents only need to support MCP stdio. They do not need to understand
Codex Skills or `.codex-plugin/plugin.json`. The MCP tools and their structured
responses are the cross-agent API.
