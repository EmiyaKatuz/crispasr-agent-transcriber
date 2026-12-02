// The provenance-enabled npm publish workflow replaces these fail-closed values
// with the digest of the plugin bundle rebuilt from the matching release tag.
export const RELEASE_TRUST = Object.freeze({
  version: null,
  pluginSha256: null,
});
