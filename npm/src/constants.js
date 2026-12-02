import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

export const PLUGIN_NAME = "crispasr-agent-transcriber";
export const GITHUB_REPOSITORY = "EmiyaKatuz/crispasr-agent-transcriber";

const packageDir = path.dirname(fileURLToPath(import.meta.url));
const packageJson = JSON.parse(
  fs.readFileSync(path.join(packageDir, "..", "package.json"), "utf8"),
);

export const PACKAGE_NAME = packageJson.name;
export const PACKAGE_VERSION = packageJson.version;

export const MODEL_SPECS = [
  {
    id: "english-q4",
    role: "english",
    purpose: "English transcription",
    filename: "cohere-transcribe-q4_k.gguf",
    revision: "4e98a8c31c95a92d651e60e3bfae4fe29fc6e026",
    sha256: "116f4c4f7ff1b03997100d3a097e13fecd84350555b9979867b241cd6803e4f5",
    sizeBytes: 1289178240,
    quantization: "q4_k",
    recommended: true,
    repo: "cstr/cohere-transcribe-03-2026-GGUF",
    description: "Default English model with lower disk and memory use.",
  },
  {
    id: "english-q5-0",
    role: "english",
    purpose: "English transcription",
    filename: "cohere-transcribe-q5_0.gguf",
    revision: "4e98a8c31c95a92d651e60e3bfae4fe29fc6e026",
    sha256: "0ee052d15d7f7cbc6831c8816d64880347bd99289600aaaac1e33abf21d9deb6",
    sizeBytes: 1738723200,
    quantization: "q5_0",
    recommended: false,
    repo: "cstr/cohere-transcribe-03-2026-GGUF",
    description: "Higher quality English option than q4_k.",
  },
  {
    id: "english-q5-1",
    role: "english",
    purpose: "English transcription",
    filename: "cohere-transcribe-q5_1.gguf",
    revision: "4e98a8c31c95a92d651e60e3bfae4fe29fc6e026",
    sha256: "8c16a55f62e65c47473b01affc965e7bcc7c9f33bbccced1a391b7d41e129753",
    sizeBytes: 1852903296,
    quantization: "q5_1",
    recommended: false,
    repo: "cstr/cohere-transcribe-03-2026-GGUF",
    description: "Alternate q5 English quantization.",
  },
  {
    id: "english-q6",
    role: "english",
    purpose: "English transcription",
    filename: "cohere-transcribe-q6_k.gguf",
    revision: "4e98a8c31c95a92d651e60e3bfae4fe29fc6e026",
    sha256: "36ba543ce576587aae88817351cfe122d1ad9e9cfcb5e11d1509ce26095e939d",
    sizeBytes: 1981355904,
    quantization: "q6_k",
    recommended: false,
    repo: "cstr/cohere-transcribe-03-2026-GGUF",
    description: "Larger English model for quality-focused local use.",
  },
  {
    id: "english-q8",
    role: "english",
    purpose: "English transcription",
    filename: "cohere-transcribe-q8_0.gguf",
    revision: "4e98a8c31c95a92d651e60e3bfae4fe29fc6e026",
    sha256: "e725a5ec9b5b9c0b7aba07b071753cae9b39ec3fbaf9f6a622c6810d5a11e3f4",
    sizeBytes: 2423803776,
    quantization: "q8_0",
    recommended: false,
    repo: "cstr/cohere-transcribe-03-2026-GGUF",
    description: "Large English model with less quantization.",
  },
  {
    id: "english-f16",
    role: "english",
    purpose: "English transcription",
    filename: "cohere-transcribe.gguf",
    revision: "4e98a8c31c95a92d651e60e3bfae4fe29fc6e026",
    sha256: "f38225c97dd8185823167cd5107370cda4bf7f77e5042cae7e254f1e6dabced4",
    sizeBytes: 4136505120,
    quantization: "f16",
    recommended: false,
    repo: "cstr/cohere-transcribe-03-2026-GGUF",
    description: "Largest English option from the upstream GGUF repo.",
  },
  {
    id: "chinese-q4",
    role: "chinese",
    purpose: "Chinese transcription",
    filename: "qwen3-asr-1.7b-q4_k.gguf",
    revision: "674df5d44b50a63e7102a18895ed20e3f91de301",
    sha256: "ec197cef7ccc589fdcae1becc3f4a3de119d0a41e790b898b519b1a048dad8d4",
    sizeBytes: 1490915200,
    quantization: "q4_k",
    recommended: true,
    repo: "cstr/qwen3-asr-1.7b-GGUF",
    description: "Default Chinese model with practical disk and memory use.",
  },
  {
    id: "chinese-q8",
    role: "chinese",
    purpose: "Chinese transcription",
    filename: "qwen3-asr-1.7b-q8_0.gguf",
    revision: "674df5d44b50a63e7102a18895ed20e3f91de301",
    sha256: "9851ab996591a2d0cb0efb216002764b509c86bd40c95e613d7b65b8e69c8a6e",
    sizeBytes: 2506723200,
    quantization: "q8_0",
    recommended: false,
    repo: "cstr/qwen3-asr-1.7b-GGUF",
    description: "Larger Chinese model with less quantization.",
  },
  {
    id: "chinese-f16",
    role: "chinese",
    purpose: "Chinese transcription",
    filename: "qwen3-asr-1.7b-f16.gguf",
    revision: "674df5d44b50a63e7102a18895ed20e3f91de301",
    sha256: "ac6c58f9cb0f2bb22290319cde01b0e25a2c1f1ee69aa2f1a9265f29a8bfc9d7",
    sizeBytes: 4704800576,
    quantization: "f16",
    recommended: false,
    repo: "cstr/qwen3-asr-1.7b-GGUF",
    description: "Largest Chinese option from the upstream GGUF repo.",
  },
  {
    id: "lid-q2",
    role: "lid",
    purpose: "English/Chinese language detection",
    filename: "firered-lid-q2_k.gguf",
    revision: "417001762e0c60dc6b0fc5afcb6b28badb9a1b45",
    sha256: "090274b59a2132450fe28a1ba725e4b1f4a099c4eca0ae1e73fcd51b9a4575d6",
    sizeBytes: 366864704,
    quantization: "q2_k",
    recommended: false,
    repo: "cstr/firered-lid-GGUF",
    description: "Smallest local language-detection option.",
  },
  {
    id: "lid-q4",
    role: "lid",
    purpose: "English/Chinese language detection",
    filename: "firered-lid-q4_k.gguf",
    revision: "417001762e0c60dc6b0fc5afcb6b28badb9a1b45",
    sha256: "f83eee40c5c00c5de4cca52c91a60c3fcf8608851d44ef0e841fdb2e569770c2",
    sizeBytes: 569688704,
    quantization: "q4_k",
    recommended: true,
    repo: "cstr/firered-lid-GGUF",
    description: "Default local language-detection model.",
  },
  {
    id: "lid-q8",
    role: "lid",
    purpose: "English/Chinese language detection",
    filename: "firered-lid-q8_0.gguf",
    revision: "417001762e0c60dc6b0fc5afcb6b28badb9a1b45",
    sha256: "416d3e431e6e20bd78e78e545ad6b91fe40d254ac66190d36a4d9127e66aebdb",
    sizeBytes: 1002769024,
    quantization: "q8_0",
    recommended: false,
    repo: "cstr/firered-lid-GGUF",
    description: "Larger language-detection option with less quantization.",
  },
  {
    id: "lid-f16",
    role: "lid",
    purpose: "English/Chinese language detection",
    filename: "firered-lid-f16.gguf",
    revision: "417001762e0c60dc6b0fc5afcb6b28badb9a1b45",
    sha256: "f441cf09eb8fa1dc0657ca81aee36572636656e6077375058ce807496566ca7f",
    sizeBytes: 1814794560,
    quantization: "f16",
    recommended: false,
    repo: "cstr/firered-lid-GGUF",
    description: "Largest language-detection option from the upstream GGUF repo.",
  },
].map((model) => ({
  ...model,
  url: `https://huggingface.co/${model.repo}`,
  downloadUrl: `https://huggingface.co/${model.repo}/resolve/${model.revision}/${model.filename}`,
}));

export const RECOMMENDED_MODEL_IDS = MODEL_SPECS.filter((model) => model.recommended).map(
  (model) => model.id,
);

export const MANAGED_ENTRIES = [
  ".codex-plugin",
  ".mcp.json",
  ".venv",
  "AGENTS.md",
  "LICENSE",
  "README.md",
  "assets",
  "docs",
  "mcp_server",
  "pyproject.toml",
  "scripts",
  "skills",
  "src",
  "uv.lock",
];

export function defaultTargetDir(homeDir = os.homedir()) {
  return path.join(homeDir, "plugins", PLUGIN_NAME);
}

export function defaultMarketplacePath(homeDir = os.homedir()) {
  return path.join(homeDir, ".agents", "plugins", "marketplace.json");
}

export function defaultReleaseBase() {
  return (
    process.env.CRISPASR_INSTALLER_RELEASE_BASE ||
    `https://github.com/${GITHUB_REPOSITORY}/releases/download`
  );
}
