export const statuses: Record<string,string> = {
  planned:"已规划", queued:"已入队", pending:"待执行", running:"进行中", waiting_gate:"待确认",
  completed:"已完成", failed:"失败", skipped:"已跳过", cancelled:"已取消",
};
export const names: Record<string,string> = {
  trend_validation:"趋势预评估", analysis:"参考视频分析", planner:"规划建议", storyboard:"脚本与分镜",
  proxy_720:"生成 720p 代理", scene_detect:"原片切镜", preflight:"归因与库存预检",
  mix:"混剪与审核", render:"渲染与审核", title_rewrite:"创意标题改写", publish:"核对发布计划",
};
