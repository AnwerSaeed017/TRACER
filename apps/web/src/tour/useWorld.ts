import { useEffect, useRef, useState, type RefObject } from "react";
import type { Told, View, World } from "./world/World";

/** The three-dimensional world on a canvas. It is fetched only where it is used, and everything a
 *  page says stays true without it: some browsers cannot draw it. */
export function useWorld(view: View | null, labels: RefObject<HTMLElement | null>, told: Partial<Told> = {}, voyage = true) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const world = useRef<World>(null);
  const [state, setState] = useState<"coming" | "ready" | "none">("coming");
  const latest = useRef({ view, told });
  latest.current = { view, told };

  useEffect(() => {
    let gone = false;
    void import("./world/World")
      .then(({ World: Made }) => {
        if (gone || !canvas.current) return;
        world.current = new Made(
          canvas.current,
          {
            onDrag: (days) => latest.current.told.onDrag?.(days),
            onDay: (day) => latest.current.told.onDay?.(day),
            onReady: () => setState("ready"),
          },
          () => labels.current?.querySelectorAll<HTMLElement>("[data-at]") ?? [],
          voyage,
        );
        if (latest.current.view) world.current.show(latest.current.view);
      })
      .catch(() => setState("none"));
    return () => {
      gone = true;
      world.current?.dispose();
      world.current = null;
    };
  }, [labels, voyage]);

  const shown = JSON.stringify(view);
  useEffect(() => {
    if (latest.current.view) world.current?.show(latest.current.view);
  }, [shown]);
  return { canvas, world, state };
}
