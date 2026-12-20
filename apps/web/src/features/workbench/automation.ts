import type { LiveSession } from "../video-tools/live-host";
import type { Batch, DailyRules } from "./daily";

export const taskNames = {collection:"每日采集", track_a_mix:"每日自动混剪"};
type Task = keyof typeof taskNames;
export type Automation = {
  task: Task; enabled: boolean; run_time_local: string; timezone: string; frequency:string;
  config: DailyRules; last_run: Batch | null; next_run_at: string | null;
};

export function automations({call}: Pick<LiveSession,"call">, projectId: string) {
  const query = "?" + new URLSearchParams({project_id:projectId});
  const write = (method: string, body: object) => ({
    method, body: JSON.stringify(body), headers: {"Content-Type":"application/json"},
  });
  return {
    list: (signal?: AbortSignal) => call<Automation[]>("/automations"+query, { signal }),
    enable: (task:Task, enabled:boolean) => call<Automation>("/automations/"+task+query,write("PUT",{enabled})),
    run: (task:Task, id = crypto.randomUUID()) => call<Batch>("/automations/"+task+"/run"+query,write("POST",{request_id:id})),
  };
}
