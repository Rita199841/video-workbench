export type Tool = "viral-clone" | "element-swap";
export type UsageScope = "reference_only" | "licensed_editable" | "internal_original";
export type Product = string;

export interface PackConfig {
  locale?: string;
  brief?: string | Record<string, unknown>;
  tone?: string;
  banned_words?: string[];
  conflicting_terms?: string[];
  governance?: Record<string, unknown>;
  extensions?: Record<string, unknown>;
}

export interface ProjectInput {
  name: string;
  product: Product;
  claims: string[];
  forbidden: string[];
  pack_config: PackConfig;
}
export type Role = "member" | "editor" | "admin";

export interface Asset {
  dhash?: string | null;
  similarAssetIds?: string[];
  id: string;
  projectId: string;
  versionId: string;
  name: string;
  scope: UsageScope;
  referenceUrl?: string;
  durationSec: number;
}

export interface Project extends ProjectInput {
  id: string;
  role: Role;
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
  createProject(data: ProjectInput): Promise<Project>;
  bindReference(projectId: string, url: string, file: File): Promise<Asset>;
  submit(input: Submission): Promise<Run>;
  review(input: ReviewInput): Promise<Run>;
  revise(input: RevisionInput): Promise<Run>;
  getBundle(projectId: string, bundleVersionId: string): Promise<Blob>;
}
