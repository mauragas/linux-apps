import { resolve } from "node:path";
import { parseArgs } from "node:util";

/**
 * Shared argument parsing for the build scripts (build.js, stylus.js).
 *
 * Meson invokes them as:
 *   <script> --out <dir> --cwd <dir> <entry-files...> [--src <dir>]
 * (--src may follow the entry files, hence interspersed options.)
 *
 * @param {string} usage
 * @param {{ withSrc?: boolean }} [options]
 * @returns {{ out: string, cwd: string, src: string | null, entries: string[] }}
 */
export function parseBuildArgs(usage, { withSrc = false } = {}) {
  let values, positionals;
  try {
    ({ values, positionals } = parseArgs({
      args: process.argv.slice(2),
      options: {
        out: { type: "string", short: "o" },
        cwd: { type: "string" },
        ...(withSrc ? { src: { type: "string" } } : {}),
      },
      allowPositionals: true,
    }));
  } catch (e) {
    console.error(`${e.message}\n${usage}`);
    process.exit(1);
  }

  if (positionals.length <= 0 || !values.out) {
    console.error(usage);
    process.exit(1);
  }

  const cwd = resolve(process.cwd(), values.cwd || process.env.INIT_CWD || ".");
  return {
    out: values.out,
    cwd,
    src: withSrc ? resolve(cwd, values.src || ".") : null,
    entries: positionals,
  };
}
