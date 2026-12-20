import Link from "next/link";
import { useVideoTools } from "../video-tools/VideoToolsProvider";

export function DeliveryLinks({outputId}:{outputId:string}) {
  const {project} = useVideoTools();
  const query = new URLSearchParams({projectId:project.id,outputId});
  return <div className="studio-actions">
    <Link className="studio-link" href={"/assets?tab=titles&"+query}>标题库 →</Link>
    <Link className="studio-link" href={"/publish?"+query}>前往发布 →</Link>
  </div>;
}
