import { Application } from "./application.js";

export function main(argv: string[]): number {
  return new Application().run(argv);
}
