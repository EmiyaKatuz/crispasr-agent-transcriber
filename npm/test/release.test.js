import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";

import AdmZip from "adm-zip";

import { InstallerError } from "../src/errors.js";
import {
  assertSafeArchiveEntry,
  assertSafeReleaseBase,
  expectedChecksum,
  extractZipSafely,
} from "../src/release.js";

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
