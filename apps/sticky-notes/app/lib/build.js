import { resolve } from "node:path";

import { build } from "esbuild";

import { parseBuildArgs } from "./cli.js";

const USAGE =
  "Usage: build.js --out <out-dir> --cwd <cwd-dir> --src <src-dir> <entry-files...>";

const { out, cwd, src, entries } = parseBuildArgs(USAGE, { withSrc: true });

function isExternalPath(resolveArgs, externalPath) {
  if (resolveArgs.kind === "entry-point") return false;
  const absolutePath = resolve(resolveArgs.resolveDir, resolveArgs.path);
  const absoluteExternalPath = resolve(externalPath);
  // Exact dir or a path beneath it; a bare prefix match would also treat
  // a sibling like `src-other/` as external.
  const isInside = absolutePath === absoluteExternalPath
    || absolutePath.startsWith(absoluteExternalPath + "/");
  return (resolveArgs.path.startsWith("./") || resolveArgs.path.startsWith("../"))
    && isInside;
}

function externalPlugin(externalPath) {
  return {
    name: "external",
    setup(builder) {
      builder.onResolve({ filter: /.*/ }, (resolveArgs) => {
        if (isExternalPath(resolveArgs, externalPath)) {
          return { external: true };
        }
      });
    },
  };
}

await build({
  entryPoints: entries.map((path) => resolve(cwd, path)),
  outdir: resolve(cwd, out),
  bundle: true,
  external: ["gi://*"],
  treeShaking: true,
  format: "esm",
  plugins: [externalPlugin(resolve(src, "src"))],
  // No inline source maps in the installed bundle: GJS does not consume
  // them, and they only bloat (and de-canonicalise) the shipped JS.
  sourcemap: false,
})
  .then(() => console.log("JS Build complete"));
