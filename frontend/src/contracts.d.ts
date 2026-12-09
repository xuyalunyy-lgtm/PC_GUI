// V2 command boundary; command-specific values remain owned by Python.
type RequestId = string;
type DocumentRevision = number;

interface CommandPayload {
  request_id?: RequestId;
  base_revision?: DocumentRevision;
  [field: string]: unknown;
}

interface CommandMessage {
  type: "command";
  name: string;
  payload: CommandPayload;
}

interface CanvasIntent {
  type: string;
  interaction_id?: string;
  [field: string]: unknown;
}

interface CommandResult {
  request_id?: RequestId;
  command?: string;
  ok?: boolean;
  error?: string;
  message?: string;
  revision?: DocumentRevision;
  revision_conflict?: boolean;
  transport_error?: boolean;
  timeout?: boolean;
  [field: string]: unknown;
}

interface EditFailure {
  ok: false;
  error?: string;
  property_error?: true;
  blocked?: true;
  cancelled?: true;
}

interface EditPayload {
  dsl_user_edited?: boolean;
  dsl_text?: string;
  dsl_base_revision?: DocumentRevision;
}

type FlushResult = { ok: true; payload: EditPayload } | EditFailure;
type DispatchResult = { ok: true; sent: true } | EditFailure;
type DispatchOutcome = DispatchResult | Promise<DispatchResult>;
type Dispatch = () => DispatchOutcome;

interface EditAdapter {
  needsFlush?: () => boolean;
  validate?: () => EditFailure | null;
  commit?: () => void;
  getInflight?: () => readonly PromiseLike<CommandResult | null | undefined>[];
  hasPending?: () => boolean;
  onFailure?: (result: EditFailure) => void;
  getPayload?: () => EditPayload;
}

interface EditTransaction {
  flushPendingEdits(): Promise<FlushResult>;
  dispatch(action: string, send: Dispatch): DispatchOutcome;
}

interface CommandClientOptions {
  send(message: CommandMessage): void;
  sendIntent(intent: CanvasIntent): void;
  editSession?: EditTransaction;
  setTimeout?: (callback: () => void, delay: number) => number;
  clearTimeout?: (id: number) => void;
  now?: () => number;
  timeoutMs?: number;
}

interface CommandRequestOptions {
  /** Overrides the client default; 0 waits for the host reply without a deadline. */
  timeoutMs?: number;
}

interface CommandDispatcher {
  command(name: string, payload?: CommandPayload): Promise<DispatchResult>;
  commandAsync(name: string, payload?: CommandPayload, options?: CommandRequestOptions): Promise<CommandResult>;
  intent(intent: CanvasIntent): Promise<DispatchResult>;
  resolveCommandResult(result: CommandResult | null | undefined): boolean;
}

interface Window {
  CommandClient: { create(options: CommandClientOptions): CommandDispatcher };
  EditSession: { create(adapter?: EditAdapter): EditTransaction };
}
