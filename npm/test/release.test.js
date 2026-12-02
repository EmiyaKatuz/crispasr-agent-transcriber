import assert from "node:assert/strict";
import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";

import AdmZip from "adm-zip";

import { InstallerError } from "../src/errors.js";
import {
  assertSafeArchiveEntry,
  assertSafeDownloadRedirect,
  assertSafeReleaseBase,
  expectedChecksum,
  extractZipSafely,
  fetchReleaseBundle,
} from "../src/release.js";

function sha256(value) {
  return crypto.createHash("sha256").update(value).digest("hex");
}

function downloadResponse(url, body) {
  const response = new Response(body, { status: 200 });
  Object.defineProperty(response, "url", { value: url });
  return response;
}

test("checksum parser selects the requested asset", () => {
  const hash = "a".repeat(64);
  assert.equal(expectedChecksum(`${hash}  plugin.zip\n`, "plugin.zip"), hash);
  assert.equal(expectedChecksum(`${hash}  other.zip\n`, "plugin.zip"), null);
});

test("unsafe archive paths are rejected", () => {
  for (const entry of ["../escape.txt", "/absolute.txt", "C:/escape.txt"]) {
    assert.throws(() => assertSafeArchiveEntry(entry), InstallerError);
  }
});

test("release downloads require HTTPS except for localhost tests", () => {
  assert.equal(assertSafeReleaseBase("https://github.com/example/releases/"), "https://github.com/example/releases");
  assert.equal(assertSafeReleaseBase("http://127.0.0.1:8080"), "http://127.0.0.1:8080");
  assert.throws(
    () => assertSafeReleaseBase("http://downloads.example.com/releases"),
    InstallerError,
  );
});

test("release redirects stay on approved download origins", () => {
  const request = "https://github.com/example/project/releases/download/v1.0.0/plugin.zip";
  const approved = "https://release-assets.githubusercontent.com/example/plugin.zip";
  assert.equal(assertSafeDownloadRedirect(request, approved), approved);
  assert.throws(
    () => assertSafeDownloadRedirect(request, "https://downloads.example/plugin.zip"),
    (error) => error instanceof InstallerError && error.code === "unsafe_release_redirect",
  );
});

test("same-origin checksum cannot replace the npm-pinned digest", async () => {
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "crispasr-trust-test-"));
  const version = "1.2.3";
  const filename = `crispasr-agent-transcriber-plugin-${version}.zip`;
  const maliciousArchive = Buffer.from("origin-controlled plugin");
  let requests = 0;
  try {
    await assert.rejects(
      fetchReleaseBundle({
        version,
        releaseBase: "https://downloads.example/releases",
        destinationDir: temporary,
        releaseTrust: { version, pluginSha256: sha256("trusted plugin") },
        fetchImpl: async (url) => {
          requests += 1;
          return downloadResponse(
            url,
            `${sha256(maliciousArchive)}  ${filename}\n`,
          );
        },
      }),
      (error) =>
        error instanceof InstallerError && error.code === "untrusted_release_checksum",
    );
    assert.equal(requests, 1);
  } finally {
    fs.rmSync(temporary, { recursive: true, force: true });
  }
});

test("npm-pinned checksum rejects substituted archive bytes", async () => {
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "crispasr-bytes-test-"));
  const version = "1.2.3";
  const filename = `crispasr-agent-transcriber-plugin-${version}.zip`;
  const trustedDigest = sha256("trusted plugin");
  try {
    await assert.rejects(
      fetchReleaseBundle({
        version,
        releaseBase: "https://downloads.example/releases",
        destinationDir: temporary,
        releaseTrust: { version, pluginSha256: trustedDigest },
        fetchImpl: async (url) =>
          downloadResponse(
            url,
            url.endsWith("/SHA256SUMS")
              ? `${trustedDigest}  ${filename}\n`
              : Buffer.from("substituted plugin"),
          ),
      }),
      (error) => error instanceof InstallerError && error.code === "checksum_mismatch",
    );
  } finally {
    fs.rmSync(temporary, { recursive: true, force: true });
  }
});

test("npm-pinned release bundles retain normal download behavior", async () => {
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "crispasr-trusted-test-"));
  const version = "1.2.3";
  const filename = `crispasr-agent-transcriber-plugin-${version}.zip`;
  const archive = Buffer.from("trusted plugin");
  const digest = sha256(archive);
  try {
    const bundle = await fetchReleaseBundle({
      version,
      releaseBase: "https://downloads.example/releases",
      destinationDir: temporary,
      releaseTrust: { version, pluginSha256: digest },
      fetchImpl: async (url) =>
        downloadResponse(
          url,
          url.endsWith("/SHA256SUMS") ? `${digest}  ${filename}\n` : archive,
        ),
    });
    assert.equal(bundle.sha256, digest);
    assert.deepEqual(fs.readFileSync(bundle.archivePath), archive);
  } finally {
    fs.rmSync(temporary, { recursive: true, force: true });
  }
});

test("safe zip extracts under the destination", () => {
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "crispasr-zip-test-"));
  try {
    const archivePath = path.join(temporary, "plugin.zip");
    const outputPath = path.join(temporary, "output");
    const archive = new AdmZip();
    archive.addFile("plugin/README.md", Buffer.from("ready\n"));
    archive.writeZip(archivePath);

    extractZipSafely(archivePath, outputPath);
    assert.equal(
      fs.readFileSync(path.join(outputPath, "plugin", "README.md"), "utf8"),
      "ready\n",
    );
  } finally {
    fs.rmSync(temporary, { recursive: true, force: true });
  }
});

test("extraction assigns safe modes even when the archive grants write or special bits", () => {
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "crispasr-mode-test-"));
  const chmod = fs.chmodSync;
  const requestedModes = new Map();
  try {
    const archive = new AdmZip();
    archive.addFile("plugin/scripts/run.py", Buffer.from("pass\n"));
    archive.getEntry("plugin/scripts/run.py").attr = (0o107777 << 16) >>> 0;
    const archivePath = path.join(temporary, "bundle.zip");
    archive.writeZip(archivePath);
    fs.chmodSync = (file, mode) => {
      requestedModes.set(path.resolve(file), mode);
      return chmod(file, mode);
    };
    const output = path.join(temporary, "output");
    extractZipSafely(archivePath, output);
    const script = path.join(output, "plugin", "scripts", "run.py");
    assert.equal(requestedModes.get(script), 0o644);
    assert.equal(requestedModes.get(path.dirname(script)), 0o755);
    if (process.platform !== "win32") {
      assert.equal(fs.statSync(script).mode & 0o7777, 0o644);
      assert.equal(fs.statSync(path.dirname(script)).mode & 0o7777, 0o755);
    }
  } finally {
    fs.chmodSync = chmod;
    fs.rmSync(temporary, { recursive: true, force: true });
  }
});

for (const type of [0o120000, 0o010000, 0o020000]) {
  test(`archive special entry ${type.toString(8)} is rejected before extraction`, () => {
    const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "crispasr-special-test-"));
    try {
      const archive = new AdmZip();
      archive.addFile("plugin/entry", Buffer.from("target"));
      archive.getEntry("plugin/entry").attr = ((type | 0o777) << 16) >>> 0;
      const archivePath = path.join(temporary, "bundle.zip");
      archive.writeZip(archivePath);
      const output = path.join(temporary, "output");
      assert.throws(() => extractZipSafely(archivePath, output), InstallerError);
      assert.equal(fs.existsSync(output), false);
    } finally {
      fs.rmSync(temporary, { recursive: true, force: true });
    }
  });
}
