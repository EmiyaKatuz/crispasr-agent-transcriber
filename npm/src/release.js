import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";

import AdmZip from "adm-zip";

import { InstallerError } from "./errors.js";

const SHA256_RE = /^[0-9a-f]{64}$/;
const GITHUB_RELEASE_REDIRECT_ORIGINS = new Set([
  "https://release-assets.githubusercontent.com",
  "https://objects.githubusercontent.com",
]);

export function assertSafeReleaseBase(releaseBase) {
  let parsed;
  try {
    parsed = new URL(releaseBase);
  } catch {
    throw new InstallerError("The release base URL is invalid.", "invalid_release_url");
  }
  const localHttp =
    parsed.protocol === "http:" &&
    ["127.0.0.1", "localhost", "::1"].includes(parsed.hostname);
  if (parsed.protocol !== "https:" && !localHttp) {
    throw new InstallerError(
      "Release downloads require HTTPS (except localhost test servers).",
      "invalid_release_url",
      { url: releaseBase },
    );
  }
  return parsed.toString().replace(/\/$/, "");
}

export function assertSafeDownloadRedirect(requestUrl, responseUrl) {
  let requested;
  let final;
  try {
    requested = new URL(requestUrl);
    final = new URL(responseUrl);
  } catch {
    throw new InstallerError(
      "The release download returned an invalid final URL.",
      "unsafe_release_redirect",
      { url: requestUrl, finalUrl: responseUrl },
    );
  }
  const allowedOrigins = new Set([requested.origin]);
  if (requested.origin === "https://github.com") {
    for (const origin of GITHUB_RELEASE_REDIRECT_ORIGINS) {
      allowedOrigins.add(origin);
    }
  }
  if (!allowedOrigins.has(final.origin)) {
    throw new InstallerError(
      "The release download redirected to an unapproved origin.",
      "unsafe_release_redirect",
      { url: requestUrl, finalUrl: responseUrl },
    );
  }
  return final.toString();
}

export async function downloadFile(url, destination, fetchImpl = globalThis.fetch) {
  const response = await fetchImpl(url, {
    headers: { "User-Agent": "crispasr-agent-transcriber-installer" },
    redirect: "follow",
  });
  if (!response.ok || !response.body) {
    throw new InstallerError(
      `Download failed with HTTP ${response.status}.`,
      "download_failed",
      { url, status: response.status },
    );
  }
  assertSafeDownloadRedirect(url, response.url);
  await pipeline(Readable.fromWeb(response.body), fs.createWriteStream(destination));
}

export function sha256File(filePath) {
  const hash = crypto.createHash("sha256");
  hash.update(fs.readFileSync(filePath));
  return hash.digest("hex");
}

export function expectedChecksum(checksumText, filename) {
  for (const line of checksumText.split(/\r?\n/)) {
    const match = line.trim().match(/^([0-9a-fA-F]{64})\s+\*?(.+)$/);
    if (match && path.basename(match[2].trim()) === filename) {
      return match[1].toLowerCase();
    }
  }
  return null;
}

export function trustedPluginChecksum(version, releaseTrust) {
  const expected = releaseTrust?.pluginSha256;
  if (releaseTrust?.version !== version || !SHA256_RE.test(expected)) {
    throw new InstallerError(
      "This npm installer does not contain trust data for the requested plugin release.",
      "untrusted_release",
      { version },
    );
  }
  return expected;
}

export function assertSafeArchiveEntry(entryName) {
  const normalized = entryName.replaceAll("\\", "/");
  const parts = normalized.split("/").filter(Boolean);
  if (
    normalized.startsWith("/") ||
    /^[a-zA-Z]:/.test(normalized) ||
    parts.includes("..")
  ) {
    throw new InstallerError(
      "The plugin archive contains an unsafe path.",
      "unsafe_archive",
      { entry: entryName },
    );
  }
}

export function extractZipSafely(archivePath, destination) {
  const archive = new AdmZip(archivePath);
  const entries = archive.getEntries();
  for (const entry of entries) {
    assertSafeArchiveEntry(entry.entryName);
    const type = (entry.attr >>> 16) & 0o170000;
    const expectedType = entry.isDirectory ? 0o040000 : 0o100000;
    if (type !== 0 && type !== expectedType) {
      throw new InstallerError(
        "Plugin archives must contain only regular files and directories.",
        "unsafe_archive",
        { entry: entry.entryName },
      );
    }
    // The plugin bundle invokes scripts through their interpreter (all files are 0644).
    // Set our policy before adm-zip writes files, including children of directory entries.
    entry.attr = ((expectedType | (entry.isDirectory ? 0o755 : 0o644)) << 16) >>> 0;
  }
  fs.mkdirSync(destination, { recursive: true });
  for (const entry of entries) {
    archive.extractEntryTo(entry, destination, true, true, true);
  }
  normalizePluginPermissions(destination);
}

export function normalizePluginPermissions(target) {
  const stat = fs.lstatSync(target);
  if (!stat.isDirectory() && !stat.isFile()) {
    throw new InstallerError(
      "Plugin code must contain only regular files and directories.",
      "unsafe_plugin_entry",
      { path: target },
    );
  }
  const mode = stat.isDirectory() ? 0o755 : 0o644;
  fs.chmodSync(target, mode);
  if (process.platform !== "win32" && (fs.lstatSync(target).mode & 0o7777) !== mode) {
    throw new InstallerError(
      "Could not establish safe plugin permissions.",
      "unsafe_plugin_permissions",
      { path: target },
    );
  }
  if (stat.isDirectory()) {
    for (const entry of fs.readdirSync(target)) {
      normalizePluginPermissions(path.join(target, entry));
    }
  }
}

export async function fetchReleaseBundle({
  version,
  releaseBase,
  destinationDir,
  releaseTrust,
  fetchImpl = globalThis.fetch,
}) {
  const trustedExpected = trustedPluginChecksum(version, releaseTrust);
  const filename = `crispasr-agent-transcriber-plugin-${version}.zip`;
  const archivePath = path.join(destinationDir, filename);
  const checksumPath = path.join(destinationDir, "SHA256SUMS");
  const versionBase = `${assertSafeReleaseBase(releaseBase)}/v${version}`;

  await downloadFile(`${versionBase}/SHA256SUMS`, checksumPath, fetchImpl);

  const checksumText = fs.readFileSync(checksumPath, "utf8");
  const expected = expectedChecksum(checksumText, filename);
  if (!expected) {
    throw new InstallerError(
      "The release checksum file does not list the plugin archive.",
      "checksum_missing",
      { filename },
    );
  }
  if (expected !== trustedExpected) {
    throw new InstallerError(
      "The release checksum does not match the digest embedded in the npm installer.",
      "untrusted_release_checksum",
      { filename, expected, trustedExpected },
    );
  }
  await downloadFile(`${versionBase}/${filename}`, archivePath, fetchImpl);
  const actual = sha256File(archivePath);
  if (actual !== trustedExpected) {
    throw new InstallerError(
      "The downloaded plugin archive failed SHA-256 verification.",
      "checksum_mismatch",
      { filename, expected: trustedExpected, actual },
    );
  }
  return { archivePath, filename, sha256: actual };
}
