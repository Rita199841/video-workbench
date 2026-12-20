// Legacy route imports resolve to the shared, lightweight production flow.
import { Studio } from "../studio/Studio";

export function ViralCloneWorkspace(_props: {area?: "a" | "b" | "research"}) {
  return <Studio />;
}
