import { COMPANIES } from "./environment.mjs";
import { operator } from "./companies";

/** Loads the goods and orders of every company. */
export default function setup(): void {
  const load = Object.values(COMPANIES).map((id) => `tracer demo --tenant ${id} >/dev/null`);
  for (let i = 0; i < load.length; i += 5)
    operator("sh", "-c", `${load.slice(i, i + 5).map((l) => `${l} & p="$p $!"`).join("; ")}; for x in $p; do wait $x || exit 1; done`);
}
