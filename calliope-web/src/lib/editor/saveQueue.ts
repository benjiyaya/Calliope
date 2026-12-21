/**
 * Debounced, retried write-through queue for the video editor's autosave.
 *
 * Ported in spirit from nexu-io/opentv `web/src/store/canvasSaves.ts`
 * (Apache-2.0): a 250 ms debounce, an immutable-snapshot write so a newer edit
 * always supersedes a failed one, 1 s / 2 s / 4 s retry backoff, and a
 * terminal "conflict" path (the server rejected the base revision) that stops
 * retrying and hands control back to the caller.
 *
 * Framework-free: the editor store drives it; nothing here touches the DOM.
 */

export type SaveStatus = 'synced' | 'syncing' | 'error';

export interface SaveQueueOptions<T> {
	/** Persist one immutable snapshot. Reject to trigger the retry path. */
	write: (snapshot: T) => Promise<void>;
	/** True for an error the queue must NOT retry (e.g. HTTP 409 stale revision). */
	isConflict?: (error: unknown) => boolean;
	/** Called once per conflict after the snapshot is dropped. */
	onConflict?: (error: unknown) => Promise<void> | void;
	onStatus?: (status: SaveStatus) => void;
	debounceMs?: number;
	backoffMs?: number[];
}

export interface SaveQueue<T> {
	/** Stage the newest snapshot; writes are debounced. */
	enqueue(snapshot: T): void;
	/** Write everything staged now. Rejects with the last write error. */
	flush(): Promise<void>;
	/** Retry a failed write immediately (the "Retry" button). */
	retry(): void;
	/** Drop the staged snapshot (the caller is about to reload server state). */
	discard(): void;
	getStatus(): SaveStatus;
	dispose(): void;
}

export function createSaveQueue<T>(options: SaveQueueOptions<T>): SaveQueue<T> {
	const backoff = options.backoffMs ?? [1000, 2000, 4000];
	// Immutable closure: whatever was staged when a write began is what gets
	// written — a newer edit swaps the box, it never mutates the one in flight.
	let staged: { snapshot: T } | null = null;
	let inFlight: Promise<void> | null = null;
	let timer: ReturnType<typeof setTimeout> | null = null;
	let failures = 0;
	let lastError: unknown = null;
	let status: SaveStatus = 'synced';
	let disposed = false;

	function setStatus(next: SaveStatus) {
		if (status === next) return;
		status = next;
		options.onStatus?.(next);
	}

	function schedule(ms: number) {
		if (timer) clearTimeout(timer);
		timer = setTimeout(() => {
			timer = null;
			// Automatic runs report through the status, not a rejection.
			void drain().catch(() => undefined);
		}, ms);
	}

	async function drain(): Promise<void> {
		if (inFlight) return inFlight;
		inFlight = (async () => {
			while (staged && !disposed) {
				const snapshot = staged.snapshot;
				try {
					await options.write(snapshot);
					if (staged?.snapshot === snapshot) staged = null;
					failures = 0;
					lastError = null;
					setStatus(staged ? 'syncing' : 'synced');
				} catch (error) {
					if (options.isConflict?.(error)) {
						if (staged?.snapshot === snapshot) staged = null;
						failures = 0;
						lastError = null;
						setStatus(staged ? 'syncing' : 'synced');
						await options.onConflict?.(error);
						continue;
					}
					lastError = error;
					failures += 1;
					setStatus('error');
					// Retry later — a newer edit reschedules the write sooner.
					schedule(backoff[Math.min(failures - 1, backoff.length - 1)]);
					return;
				}
			}
		})();
		try {
			await inFlight;
		} finally {
			inFlight = null;
		}
		// A failed write leaves the snapshot staged and the status 'error';
		// surface it to an explicit flush() caller (e.g. before an export).
		if (lastError) throw lastError;
	}

	return {
		enqueue(snapshot) {
			staged = { snapshot };
			setStatus('syncing');
			if (!disposed) schedule(options.debounceMs ?? 250);
		},
		async flush() {
			if (timer) clearTimeout(timer);
			timer = null;
			await drain();
		},
		retry() {
			if (timer) clearTimeout(timer);
			timer = null;
			void drain().catch(() => undefined);
		},
		discard() {
			if (timer) clearTimeout(timer);
			timer = null;
			staged = null;
			failures = 0;
			lastError = null;
			if (!inFlight) setStatus('synced');
		},
		getStatus: () => status,
		dispose() {
			disposed = true;
			if (timer) clearTimeout(timer);
			timer = null;
		},
	};
}
