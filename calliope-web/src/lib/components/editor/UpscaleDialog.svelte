<script lang="ts">
	/**
	 * Native RTX VSR upscale dialog for a video clip selected on the editor
	 * timeline (right-click menu or inspector button).
	 *
	 * Upscaling is a standalone asset job (one video file → one new MP4) that
	 * runs outside the film export, so long videos never weigh on the render
	 * pipeline. On completion the result can replace the clip on the timeline
	 * (trims/transitions intact — VSR preserves frame count, fps, audio) or be
	 * appended to the video track; it also lands in the media bin's Clips tab.
	 */
	import { onDestroy, onMount } from 'svelte';
	import { useQueryClient } from '@tanstack/svelte-query';
	import { jobsApi, timelineApi, type Job, type UpscaleCapabilities } from '$lib/api';
	import Button from '$lib/components/ui/Button.svelte';
	import Icon from '$lib/components/ui/Icon.svelte';
	import Spinner from '$lib/components/ui/Spinner.svelte';
	import { t } from '$lib/i18n.svelte';
	import { toast } from '$lib/toast';
	import type { EditorStore } from '$lib/editor/editorStore.svelte';

	interface Props {
		editor: EditorStore;
	}

	let { editor }: Props = $props();

	const client = useQueryClient();

	const SCALES = [1.5, 2, 4] as const;
	const QUALITIES = [
		{ id: 'low', label: 'editor.upscale.qLow' },
		{ id: 'medium', label: 'editor.upscale.qMedium' },
		{ id: 'high', label: 'editor.upscale.qHigh' },
		{ id: 'ultra', label: 'editor.upscale.qUltra' },
	] as const;
	type Quality = (typeof QUALITIES)[number]['id'];

	const target = $derived(editor.upscaleTarget);
	const sourcePath = $derived(editor.upscaleTarget?.path ?? '');

	let loading = $state(true);
	let caps = $state<UpscaleCapabilities | null>(null);
	let info = $state<{ width?: number; height?: number; durationSec?: number } | null>(null);
	let scale = $state<number>(2);
	let quality = $state<Quality>('high');
	let cleanSource = $state(false);
	let strength = $state(100);
	let starting = $state(false);
	let phase = $state<'config' | 'running' | 'done'>('config');
	let job = $state<Job | null>(null);
	let error = $state('');
	let pollTimer: ReturnType<typeof setTimeout> | null = null;
	let pollToken = 0;

	function align8(value: number): number {
		return Math.max(16, Math.round(value / 8) * 8);
	}

	const outSize = $derived.by(() => {
		if (!info?.width || !info?.height) return null;
		const w = align8(info.width * scale);
		const h = align8(info.height * scale);
		return { w, h, tooLarge: w > 16384 || h > 16384 };
	});

	const resultPath = $derived(
		job && job.status === 'done' ? ((job.output_paths ?? [])[0] ?? null) : null,
	);
	const percent = $derived(
		job?.status === 'done' ? 100 : Math.max(0, Math.min(99, Number(job?.progress?.percent ?? 0))),
	);
	const progressMessage = $derived(
		job?.progress?.message || t('editor.upscale.running'),
	);

	async function loadInfo(): Promise<void> {
		const path = sourcePath;
		if (!path) return;
		loading = true;
		error = '';
		try {
			const [capabilities, probe] = await Promise.all([
				jobsApi
					.upscaleCapabilities()
					.catch(
						(err: unknown) =>
							({
								available: false,
								reason: err instanceof Error ? err.message : String(err),
							}) as UpscaleCapabilities,
					),
				timelineApi.probe(editor.projectId, [path]),
			]);
			caps = capabilities;
			const media = probe.media[path];
			if (media?.exists && media.width && media.height) {
				info = { width: media.width, height: media.height, durationSec: media.durationSec };
			} else {
				error = t('editor.upscale.sourceMissing');
			}
		} catch (err) {
			error = err instanceof Error ? err.message : String(err);
		} finally {
			loading = false;
		}
	}

	onMount(() => {
		void loadInfo();
	});

	onDestroy(() => {
		pollToken += 1;
		if (pollTimer) clearTimeout(pollTimer);
	});

	async function start(): Promise<void> {
		const current = target;
		if (!current || starting || !caps?.available || !outSize || outSize.tooLarge) return;
		starting = true;
		error = '';
		try {
			const res = await jobsApi.upscale(editor.projectId, {
				asset_path: current.path,
				scale,
				quality,
				clean_source: cleanSource,
				strength: strength / 100,
			});
			job = res.job;
			phase = 'running';
			pollToken += 1;
			void poll(pollToken);
		} catch (err) {
			error = err instanceof Error ? err.message : String(err);
		} finally {
			starting = false;
		}
	}

	async function poll(token: number): Promise<void> {
		const currentJob = job;
		if (!currentJob || token !== pollToken) return;
		try {
			const fresh = await jobsApi.get(currentJob.id);
			if (token !== pollToken) return;
			job = fresh;
			if (fresh.status === 'done') {
				phase = 'done';
				toast.success(t('editor.upscale.doneToast'));
				await client.invalidateQueries({ queryKey: ['jobs', editor.projectId] });
				return;
			}
			if (fresh.status === 'failed' || fresh.status === 'cancelled') {
				phase = 'config';
				error =
					fresh.error && fresh.error !== 'cancelled'
						? fresh.error
						: t('editor.upscale.cancelled');
				job = null;
				return;
			}
		} catch {
			// Transient poll failure: keep polling.
		}
		if (token !== pollToken) return;
		pollTimer = setTimeout(() => void poll(token), 700);
	}

	async function cancelJob(): Promise<void> {
		const currentJob = job;
		if (!currentJob) return;
		pollToken += 1;
		if (pollTimer) clearTimeout(pollTimer);
		try {
			await jobsApi.cancel(currentJob.id);
			error = t('editor.upscale.cancelled');
		} catch (err) {
			error = err instanceof Error ? err.message : String(err);
		}
		phase = 'config';
		job = null;
	}

	function replaceOnTimeline(): void {
		const current = target;
		if (!current || !resultPath) return;
		const changed = editor.replaceClipAsset(current.path, resultPath);
		if (changed > 0) toast.success(t('editor.upscale.replaced', { n: changed }));
		editor.closeUpscale();
	}

	async function addToTimeline(): Promise<void> {
		const current = target;
		if (!current || !resultPath) return;
		await editor.addMedia({
			id: `upscale-${job?.id ?? Date.now()}`,
			label: `${current.label} · RTX VSR`,
			kind: 'video',
			path: resultPath,
		});
		editor.closeUpscale();
	}

	function onBackdrop(event: MouseEvent): void {
		if (event.target === event.currentTarget && phase !== 'running') editor.closeUpscale();
	}

	function onKey(event: KeyboardEvent): void {
		if (event.key === 'Escape' && phase !== 'running') {
			event.preventDefault();
			editor.closeUpscale();
		}
	}
</script>

<svelte:window onkeydown={onKey} />

{#if target}
	<!-- svelte-ignore a11y_no_static_element_interactions -->
	<div class="ve-up-backdrop" role="presentation" onclick={onBackdrop}>
		<div
			class="ve-up-modal"
			role="dialog"
			aria-modal="true"
			aria-label={t('editor.upscale.title')}
			data-testid="upscale-dialog"
		>
			<header class="ve-up-head">
				<div class="ve-up-head-text">
					<span class="ve-up-eyebrow"><Icon name="sparkle" size={12} /> {t('editor.upscale.eyebrow')}</span>
					<h2 class="ve-up-title">{t('editor.upscale.title')}</h2>
					<p class="ve-up-subtitle">{t('editor.upscale.subtitle')}</p>
				</div>
				<button
					type="button"
					class="ve-up-x"
					aria-label={t('editor.upscale.close')}
					title={t('editor.upscale.close')}
					data-testid="upscale-close"
					onclick={() => editor.closeUpscale()}>×</button
				>
			</header>

			<div class="ve-up-body">
				<div class="ve-up-source">
					<span class="ve-up-source-name" title={target.label}>{target.label}</span>
					{#if info?.width && info?.height}
						<span class="ve-up-source-meta">
							{info.width}×{info.height}{#if info.durationSec} · {info.durationSec.toFixed(1)}s{/if}
						</span>
					{/if}
				</div>

				{#if loading}
					<div class="ve-up-loading"><Spinner size="sm" /> {t('common.loading')}</div>
				{:else if caps && !caps.available}
					<p class="ve-up-error" data-testid="upscale-unavailable">
						{t('editor.upscale.unavailable')} {caps.reason ?? ''}
					</p>
					<div class="ve-up-footer">
						<Button variant="secondary" size="sm" onclick={() => editor.closeUpscale()}>
							{t('editor.upscale.close')}
						</Button>
					</div>
				{:else if phase === 'running'}
					<div class="ve-up-running" data-testid="upscale-progress">
						<div class="ve-up-progress-head">
							<span>{t('editor.upscale.running')}</span>
							<span class="ve-up-percent">{Math.round(percent)}%</span>
						</div>
						<div class="ve-up-bar"><div class="ve-up-bar-fill" style:width="{Math.max(3, percent)}%"></div></div>
						<p class="ve-up-progress-msg">{progressMessage}</p>
						<p class="ve-up-hint">{t('editor.upscale.backgroundHint')}</p>
						<div class="ve-up-footer">
							<Button variant="ghost" size="sm" onclick={() => void cancelJob()}>
								<Icon name="close" size={13} /> {t('editor.upscale.cancel')}
							</Button>
							<Button variant="secondary" size="sm" onclick={() => editor.closeUpscale()}>
								{t('editor.upscale.close')}
							</Button>
						</div>
					</div>
				{:else if phase === 'done' && resultPath}
					<div class="ve-up-done" data-testid="upscale-done">
						<div class="ve-up-done-head">
							<Icon name="check" size={16} />
							<span>{t('editor.upscale.done')}</span>
						</div>
						{#if outSize}
							<p class="ve-up-progress-msg">{info?.width}×{info?.height} → {outSize.w}×{outSize.h}</p>
						{/if}
						<div class="ve-up-actions" data-testid="upscale-actions">
							<Button variant="primary" size="sm" onclick={replaceOnTimeline}>
								<Icon name="film" size={13} /> {t('editor.upscale.replace')}
							</Button>
							<Button variant="secondary" size="sm" onclick={() => void addToTimeline()}>
								<Icon name="plus" size={13} /> {t('editor.upscale.add')}
							</Button>
						</div>
						<div class="ve-up-footer">
							<Button variant="ghost" size="sm" onclick={() => editor.closeUpscale()}>
								{t('editor.upscale.close')}
							</Button>
						</div>
					</div>
				{:else}
					<div class="ve-up-field">
						<span class="ve-up-label">{t('editor.upscale.target')}</span>
						<div class="ve-up-chips">
							{#each SCALES as option (option)}
								{@const w = info?.width ? align8(info.width * option) : 0}
								{@const h = info?.height ? align8(info.height * option) : 0}
								{@const tooLarge = w > 16384 || h > 16384}
								<button
									type="button"
									class="ve-up-chip"
									class:is-active={scale === option}
									disabled={tooLarge}
									data-testid={`upscale-scale-${option}`}
									onclick={() => (scale = option)}
								>
									<strong>{option}×</strong>
									{#if w && h}<span>{w}×{h}</span>{/if}
								</button>
							{/each}
						</div>
					</div>

					<div class="ve-up-field">
						<span class="ve-up-label">{t('editor.upscale.quality')}</span>
						<div class="ve-up-chips is-four">
							{#each QUALITIES as option (option.id)}
								<button
									type="button"
									class="ve-up-chip is-plain"
									class:is-active={quality === option.id}
									onclick={() => (quality = option.id)}
								>
									{t(option.label)}
								</button>
							{/each}
						</div>
						<label class="ve-up-check">
							<input type="checkbox" bind:checked={cleanSource} />
							<span>{t('editor.upscale.cleanSource')}</span>
						</label>
					</div>

					<div class="ve-up-field">
						<div class="ve-up-label-row">
							<span class="ve-up-label">{t('editor.upscale.strength')}</span>
							<span class="ve-up-value">{strength}%</span>
						</div>
						<input
							class="ve-up-range"
							type="range"
							min="0"
							max="100"
							step="5"
							bind:value={strength}
							aria-label={t('editor.upscale.strength')}
						/>
					</div>

					{#if outSize?.tooLarge}
						<p class="ve-up-error">{t('editor.upscale.tooLarge')}</p>
					{/if}
					{#if error}
						<p class="ve-up-error" data-testid="upscale-error">{error}</p>
					{/if}

					<div class="ve-up-footer" data-testid="upscale-config-footer">
						<Button variant="ghost" size="sm" onclick={() => editor.closeUpscale()}>
							{t('editor.upscale.close')}
						</Button>
						<Button
							variant="primary"
							size="sm"
							disabled={starting || !outSize || outSize.tooLarge || !caps?.available}
							onclick={() => void start()}
						>
							<Icon name="sparkle" size={13} />
							{starting ? t('editor.upscale.starting') : t('editor.upscale.start')}
						</Button>
					</div>
				{/if}
			</div>
		</div>
	</div>
{/if}

<style>
	.ve-up-backdrop {
		position: fixed;
		inset: 0;
		z-index: 400;
		display: flex;
		align-items: center;
		justify-content: center;
		padding: 24px;
		background: rgba(4, 6, 12, 0.62);
		backdrop-filter: blur(3px);
	}
	.ve-up-modal {
		width: min(470px, calc(100vw - 32px));
		max-height: calc(100vh - 48px);
		overflow-y: auto;
		background: var(--bg-elevated);
		border: 1px solid var(--border);
		border-radius: 14px;
		box-shadow: 0 24px 64px rgba(0, 0, 0, 0.55);
		color: var(--text-primary);
	}
	.ve-up-head {
		display: flex;
		align-items: flex-start;
		justify-content: space-between;
		gap: 12px;
		padding: 16px 18px 10px;
		border-bottom: 1px solid var(--border);
	}
	.ve-up-eyebrow {
		display: inline-flex;
		align-items: center;
		gap: 5px;
		font-size: 10.5px;
		font-weight: 700;
		letter-spacing: 0.08em;
		text-transform: uppercase;
		color: var(--accent);
	}
	.ve-up-title {
		margin: 4px 0 2px;
		font-size: 17px;
		font-weight: 650;
	}
	.ve-up-subtitle {
		margin: 0;
		font-size: 12px;
		line-height: 1.45;
		color: var(--text-muted);
	}
	.ve-up-x {
		flex: none;
		width: 28px;
		height: 28px;
		border: 0;
		border-radius: 8px;
		background: transparent;
		color: var(--text-secondary);
		font-size: 18px;
		line-height: 1;
		cursor: pointer;
	}
	.ve-up-x:hover {
		background: var(--bg-surface);
		color: var(--text-primary);
	}
	.ve-up-body {
		display: flex;
		flex-direction: column;
		gap: 14px;
		padding: 14px 18px 16px;
	}
	.ve-up-source {
		display: flex;
		align-items: baseline;
		justify-content: space-between;
		gap: 12px;
		padding: 8px 10px;
		border: 1px solid var(--border);
		border-radius: 9px;
		background: var(--bg-surface);
		font-size: 12px;
	}
	.ve-up-source-name {
		font-weight: 600;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.ve-up-source-meta {
		flex: none;
		font-variant-numeric: tabular-nums;
		color: var(--text-muted);
	}
	.ve-up-loading {
		display: flex;
		align-items: center;
		gap: 8px;
		color: var(--text-muted);
		font-size: 12.5px;
	}
	.ve-up-field {
		display: flex;
		flex-direction: column;
		gap: 6px;
	}
	.ve-up-label {
		font-size: 11.5px;
		font-weight: 600;
		text-transform: uppercase;
		letter-spacing: 0.05em;
		color: var(--text-muted);
	}
	.ve-up-label-row {
		display: flex;
		justify-content: space-between;
		align-items: baseline;
	}
	.ve-up-value {
		font-size: 12px;
		font-variant-numeric: tabular-nums;
		color: var(--text-secondary);
	}
	.ve-up-chips {
		display: grid;
		grid-template-columns: repeat(3, minmax(0, 1fr));
		gap: 6px;
	}
	.ve-up-chips.is-four {
		grid-template-columns: repeat(4, minmax(0, 1fr));
	}
	.ve-up-chip {
		display: flex;
		flex-direction: column;
		align-items: center;
		gap: 1px;
		padding: 7px 4px;
		border: 1px solid var(--border);
		border-radius: 9px;
		background: var(--bg-surface);
		color: var(--text-secondary);
		font: inherit;
		font-size: 11px;
		cursor: pointer;
		line-height: 1.25;
	}
	.ve-up-chip strong {
		font-size: 13px;
		font-weight: 650;
		color: var(--text-primary);
	}
	.ve-up-chip.is-plain {
		padding: 6px 4px;
		font-size: 12px;
	}
	.ve-up-chip:hover:not(:disabled) {
		border-color: color-mix(in srgb, var(--accent) 40%, var(--border));
	}
	.ve-up-chip.is-active {
		border-color: var(--accent);
		background: color-mix(in srgb, var(--accent) 16%, var(--bg-surface));
		color: var(--text-primary);
	}
	.ve-up-chip:disabled {
		opacity: 0.4;
		cursor: not-allowed;
	}
	.ve-up-check {
		display: flex;
		align-items: center;
		gap: 7px;
		margin-top: 2px;
		font-size: 12px;
		color: var(--text-secondary);
		cursor: pointer;
	}
	.ve-up-check input {
		accent-color: var(--accent);
	}
	.ve-up-range {
		width: 100%;
		accent-color: var(--accent);
	}
	.ve-up-error {
		margin: 0;
		padding: 8px 10px;
		border-radius: 9px;
		border: 1px solid color-mix(in srgb, var(--error) 35%, var(--border));
		background: color-mix(in srgb, var(--error) 10%, transparent);
		color: var(--error);
		font-size: 12px;
		line-height: 1.45;
		word-break: break-word;
	}
	.ve-up-running,
	.ve-up-done {
		display: flex;
		flex-direction: column;
		gap: 10px;
	}
	.ve-up-progress-head {
		display: flex;
		justify-content: space-between;
		font-size: 12.5px;
		font-weight: 600;
	}
	.ve-up-percent {
		font-variant-numeric: tabular-nums;
		color: var(--accent);
	}
	.ve-up-bar {
		height: 8px;
		border-radius: 999px;
		background: var(--bg-surface);
		overflow: hidden;
	}
	.ve-up-bar-fill {
		height: 100%;
		border-radius: inherit;
		background: linear-gradient(90deg, var(--accent), color-mix(in srgb, var(--accent) 60%, #fff));
		transition: width 0.3s ease;
	}
	.ve-up-progress-msg {
		margin: 0;
		font-size: 12px;
		color: var(--text-secondary);
		word-break: break-word;
	}
	.ve-up-hint {
		margin: 0;
		font-size: 11.5px;
		color: var(--text-muted);
	}
	.ve-up-done-head {
		display: flex;
		align-items: center;
		gap: 8px;
		font-size: 14px;
		font-weight: 650;
		color: var(--text-primary);
	}
	.ve-up-actions {
		display: flex;
		flex-wrap: wrap;
		gap: 8px;
	}
	.ve-up-footer {
		display: flex;
		justify-content: flex-end;
		gap: 8px;
		padding-top: 4px;
	}
</style>
