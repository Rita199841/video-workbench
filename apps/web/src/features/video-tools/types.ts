export type Tool = "viral-clone" | "element-swap";
export type UsageScope = "reference_only" | "licensed_editable" | "internal_original";
export type Product = "lamp" | "cup";
export type Role = "member" | "editor" | "admin";

export interface Asset {
  id: string;
  projectId: string;
  versionId: string;
  name: string;
  scope: UsageScope;
  referenceUrl?: string;
  durationSec: number;
}

export interface Project {
  id: string;
  name: string;
  role: Role;
  product: Product;
  claims: string[];
  forbidden: string[];
  availableCents: number;
  scriptVersionId: string;
  assets: Asset[];
}

export type Strategy = "keep_or_real_clip" | "swap_object" | "swap_character" | "fallback_real_clip";

export interface Shot {
  id: string;
  startSec: number;
  endSec: number;
  risk: "low" | "medium" | "high";
  strategy: Strategy;
}

interface TaskInput {
  projectId: string;
  scriptVersionId: string;
  idempotencyKey: string;
}

export interface CloneInput extends TaskInput {
  tool: "viral-clone";
  referenceUrl: string;
  referenceVersionId: string;
  slotVersionIds: string[];
}

export interface SwapInput extends TaskInput {
  tool: "element-swap";
  sourceVersionId: string;
  shots: Shot[];
  skipPilot: boolean;
  decision: "standard" | "force" | "fallback";
}

export type Submission = CloneInput | SwapInput;

export interface ReviewInput {
  projectId: string;
  runId: string;
  decision: "approve" | "fallback";
}

export interface RevisionInput {
  projectId: string;
  rootDeliveryTaskId: string;
  baseVersionId: string;
  startMs: number;
  feedback: string;
  idempotencyKey: string;
}

export interface AuditEvent {
  projectId: string;
  runId: string;
  actor: string;
  at: string;
  action: string;
}

export interface OutputVersion {
  readonly label: "v1" | "v2";
  readonly videoVersionId: string;
  readonly bundleVersionId: string;
  readonly revision?: RevisionInput;
  readonly reservedCents: number;
}

export interface Run {
  id: string;
  rootDeliveryTaskId: string;
  input: Submission;
  status: "waiting_review" | "completed";
  pilot?: Shot;
  review?: ReviewInput;
  reservedCents: number;
  usage?: { gpuSeconds: number; billingStatus: "pending" };
  audit: AuditEvent[];
  versions: readonly OutputVersion[];
}

export interface WorkspaceData {
  projects: Project[];
  runs: Run[];
}

export interface VideoToolsHost {
  load(): Promise<WorkspaceData>;
  createProject(name: string, product: Product): Promise<Project>;
  bindReference(projectId: string, url: string, file: File): Promise<Asset>;
  submit(input: Submission): Promise<Run>;
  review(input: ReviewInput): Promise<Run>;
  revise(input: RevisionInput): Promise<Run>;
  getBundle(projectId: string, bundleVersionId: string): Promise<Blob>;
}
