# Bundled Archify

This distribution includes the unmodified [Archify 3.4.0 skill](https://github.com/tt-a1i/archify/tree/v3.4.0/archify) by tt-a1i. The Node.js launcher outside the archive belongs to this project. The upstream CLI, examples, schemas, renderer, source, and notices are in `runtime.tar.gz`.

The launcher checks the archive digest, extracts those bytes into a new private temporary directory and runs the upstream CLI with update checks disabled. It keeps the caller’s working directory. The launcher forwards `SIGHUP`, `SIGINT` and `SIGTERM` to the active child and removes the temporary copy after the child exits. Archify needs Node.js 18 or newer and `tar`. Use a supported local Chromium browser for browser checks.

The archive preserves [LICENSE](https://github.com/tt-a1i/archify/blob/v3.4.0/archify/LICENSE), [NOTICE](https://github.com/tt-a1i/archify/blob/v3.4.0/archify/NOTICE), [LICENSE-MIT](https://github.com/tt-a1i/archify/blob/v3.4.0/archify/LICENSE-MIT) and [third-party notices](https://github.com/tt-a1i/archify/blob/v3.4.0/archify/THIRD_PARTY_NOTICES.md), including separately licensed components. Run `node bin/archify.mjs --reference NOTICE` from this renderer directory, or read any file directly with `tar -xOf runtime.tar.gz NOTICE`.

## Source verification

The [stable release metadata](https://archify.si/skill-updates/archify/stable.json) identified the `archify` subtree at publication. The project pins that tree and the exact local archive separately. To reproduce the input in an empty directory, use Git with support for `git archive --mtime`.

```sh
git clone --depth 1 --branch v3.4.0 https://github.com/tt-a1i/archify.git upstream
test "$(git -C upstream rev-parse HEAD)" = 50e924bcff4a9c89feb831b3ba94539e9cd84f72 &&
  test "$(git -C upstream rev-parse HEAD:archify)" = d30c4c1501229edfcdd598c1d9f96044c2c4e65e &&
  git -C upstream archive --format=tar --mtime=2026-12-18T18:39:02Z HEAD:archify > archify.tar &&
  gzip -n -9 < archify.tar > runtime.tar.gz
```

Compression may vary by implementation. Compare the extracted contents with the pinned tree when reviewing a refresh. The release builder and the installed launcher require the reviewed archive’s SHA-256 digest, `5a50e2d3e0dff35dda30d6926e6fbb7439e30546ab9a8088fee0c3edc514febd`.
