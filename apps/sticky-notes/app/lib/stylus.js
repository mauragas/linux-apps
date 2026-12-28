import { basename, dirname, resolve } from "node:path";
import { mkdir, readFile, writeFile } from "node:fs/promises";

import { render } from "stylus";

import { parseBuildArgs } from "./cli.js";

const USAGE =
  "Usage: stylus.js --out <out-dir> --cwd <cwd-dir> <entry-files...>";

const { out, cwd, entries } = parseBuildArgs(USAGE);

await Promise.all(
  entries.map(async (path) => {
    const input = resolve(cwd, path);
    const output = resolve(cwd, out, basename(path)).replace(
      /\.styl$/,
      ".css",
    );

    await mkdir(dirname(output), { recursive: true });

    await writeFile(
      output,
      render((await readFile(input)).toString(), { filename: input }),
    );
  }),
);
console.log("Stylus build complete");
