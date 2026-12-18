import Link from "next/link";

export default function DisabledPage() {
  return <main className="vt vt-empty-wrap"><h1>功能未启用</h1><Link href="/">返回首页</Link></main>;
}
