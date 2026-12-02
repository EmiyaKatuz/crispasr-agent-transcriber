# Security

- Media files are local only.
- URLs are rejected as media inputs.
- Windows path inputs are checked before filesystem traversal. UNC/device network paths,
  mapped network drives and links to remote targets are rejected across media, folders,
  models and outputs. Local symlinks/junctions and extended drive-letter paths are supported;
  unrecognized reparse providers and device namespaces fail closed. This check assumes
  other users cannot concurrently replace trusted directories; it is not a filesystem sandbox.
- The default server must be on localhost.
- Remote servers require HTTPS and explicit opt-in. Managed servers bind only to loopback.
- Loopback health, backend, transcription and managed-readiness requests connect directly,
  independent of environment proxy settings, including when remote servers are allowed.
- Server URLs reject username/password userinfo before requests. URL validation errors
  omit the supplied address; transcription metadata and video manifests use the validated URL.
- The CLI reads bearer credentials from the `CRISPASR_API_KEY` environment variable.
  Explicitly opted-in remote endpoints retain HTTPX environment proxy and certificate configuration.
- Local HTTPS uses HTTPX's default trust store without environment CA overrides.
  Python callers needing a private CA can pass an explicitly configured `ssl.SSLContext`
  as `CrispASRClient(..., ssl_context=context)`.
- Managed HTTP connections verify the established peer socket's owning process before
  sending HTTP headers or media, including on reconnect. Health/backend responses alone
  are insufficient. The native server must own its sockets in the direct child process;
  launchers that delegate serving to another process are not accepted as that child.
- Managed operation requires permission to inspect that child's TCP connections (via psutil).
  Unsupported or restricted environments fail closed; an explicitly selected existing
  `server_url` retains its separate user-trust model. Failed startup terminates the child
  even when `keep_server` was requested.
- ffmpeg is called with argument lists and `shell=False`.
- Temporary WAV files are removed after use.
- Model files, media files, transcripts, keyframes, manifests, and generated outputs are ignored by Git.
- Managed server mode requires a local model path unless model auto-download is explicitly allowed.
- Auto language routing requires a local LID model path unless model auto-download is explicitly allowed.
- The plugin installer never downloads models during install/update.
- Explicit model downloads use a fixed allowlist of Hugging Face GGUF repositories and filenames.
- The npm installer accepts plugin code only from the documented GitHub Release URL.
- The downloaded plugin ZIP must match the release's SHA-256 checksum before extraction.
- ZIP paths are validated before extraction to prevent writes outside the staging directory.
- Plugin archives contain only regular files and directories. Installer-owned code files
  use mode 0644 and directories use 0755 on POSIX; permissions are applied in staging
  and checked on copied code before dependency setup or plugin registration.
  The installation root keeps existing read/traverse restrictions while removing
  group/other write access; data directories retain their existing permissions.
- Native runtime installs and updates require an exact release tag and independently
  supplied SHA-256, reject untrusted redirect origins, and verify bytes before extraction.
- Managed server startup uses the configured or already-installed runtime and never
  downloads native code implicitly.
- Installer subprocesses use argument lists with `shell=false`.
- Updates replace managed code only and preserve `models/`, `bin/`, and `outputs/`.
- Normal uninstall preserves local data; destructive removal requires `--purge-data`.
- Video understanding writes keyframe screenshots and agent context files only under the selected output directory.
- Model downloads use commit-pinned Hugging Face URLs and verify the catalog size and SHA-256
  before replacing a file. Explicit download requests also verify cached files.
- Video understanding accepts files up to 4 GiB and four hours, with 1–32 keyframes at an
  interval of at least one second. Frame extraction has a two-minute budget per video.
