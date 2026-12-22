<script lang="ts">
	/**
	 * Canvas top bar — replaces the old title card: inline-editable title,
	 * project chip + Unlink / Sandbox + link, sync pill, jobs pill (popover),
	 * and the 3D Stage / Video Editor / Tidy actions.
	 */
	import Icon from '$lib/components/ui/Icon.svelte';
	import { t } from '$lib/i18n.svelte';
	import type { Job } from '$lib/api';

	interface Props {
		canvas: { id: number; title: string; project_id: number | null; project?: { id: number; title: string } | null };
		activeSession: { id: number; title: string; project_id: number | null } | null;
		running: boolean;
		linkableProjects: { id: number; title: string }[];
		jobs: Job[];
		busy?: boolean;
		tidying: boolean;
		onRename: (title: string) => void | Promise<void>;
		onUnlink: () => void;
		onLink: (projectId: number) => void;
		onAddStage: () => void;
		onTidy: () => void;
	}

	let {
		canvas,
		activeSession,
		running,
		linkableProjects,
		jobs,
		busy = false,
		tidying,
		onRename,
		onUnlink,
		onLink,
		onAddStage,
		onTidy,
	}: Props = $props();

	let titleEditing = $state(false);
	let titleDraft = $state('');
	let jobsOpen = $state(false);
	let linkProjectId = $state('');

	$effect(() => {
		if (!titleEditing) titleDraft = canvas.title ?? '';
	});

	async function saveTitle() {
		const next = titleDraft.trim();
		titleEditing = false;
		if (!next || next === canvas.title) return;
		await onRename(next);
	}

	const activeJobs = $derived(jobs.filter((j) => j.status === 'running' || j.status === 'pending'));
	const recentJobs = $derived(
		[...jobs]
			.sort((a, b) => (b.id ?? 0) - (a.id ?? 0))
			.slice(0, 8),
	);
</script>

<div class="cv-topbar" data-testid="canvas-topbar">
	<div class="cv-topbar-left">
		{#if titleEditing}
			<input
				class="cv-title-input"
				data-testid="canvas-title-input"
				bind:value={titleDraft}
				onblur={() => void saveTitle()}
				onkeydown={(e) => {
					if (e.key === 'Enter') void saveTitle();
					if (e.key === 'Escape') titleEditing = false;
				}}
			/>
		{:else}
			<button
				type="button"
				class="cv-title-btn"
				data-testid="canvas-title"
				title={t('canvas.rename')}
				onclick={() => (titleEditing = true)}
			>
				{canvas.title}
			</button>
		{/if}

		{#if canvas.project}
			<a class="cv-chip cv-chip-project" href="/project/{canvas.project.id}">
				<Icon name="folder" size={12} />
				{canvas.project.title}
			</a>
			<button
				type="button"
				class="cv-chip-btn"
				data-testid="canvas-unlink"
				onclick={onUnlink}
				disabled={!activeSession || running}
				title={running
					? t('canvas.waitFinish')
					: activeSession
						? t('canvas.unlinkFrom', { title: canvas.project.title })
						: t('canvas.noChatYet')}
			>
				<Icon name="link-off" size={12} />
				{t('canvas.unlinkButton')}
			</button>
		{:else}
			<span class="cv-chip cv-chip-sandbox">
				<Icon name="sparkle" size={12} />
				{t('canvas.sandbox')}
			</span>
			{#if activeSession && !running}
				<select
					class="cv-link-select"
					aria-label={t('canvas.linkToProject')}
					value={linkProjectId}
					onchange={(e) => {
						const value = e.currentTarget.value;
						linkProjectId = '';
						if (value) onLink(Number(value));
					}}
				>
					<option value="">{t('canvas.linkToProject')}</option>
					{#each linkableProjects as p (p.id)}
						<option value={String(p.id)}>{p.title}</option>
					{/each}
				</select>
			{/if}
		{/if}
	</div>

	<div class="cv-topbar-right">
		<span class="cv-sync-pill" class:busy={busy || tidying} data-testid="canvas-sync-pill">
			<span class="cv-sync-dot"></span>
			{busy || tidying ? t('canvas.syncing') : t('canvas.synced')}
		</span>

		<div class="cv-jobs-wrap">
			<button
				type="button"
				class="cv-top-btn"
				data-testid="canvas-jobs-pill"
				onclick={() => (jobsOpen = !jobsOpen)}
				title={t('canvas.jobsTitle')}
			>
				{t('canvas.jobsPill', { active: activeJobs.length, total: jobs.length })}
			</button>
			{#if jobsOpen}
				<div class="cv-jobs-pop">
					<div class="cv-jobs-title">{t('canvas.jobsTitle')}</div>
					{#each recentJobs as job (job.id)}
						<div class="cv-job-row">
							<span class="cv-job-id">#{job.id}</span>
							<span class="cv-job-kind">{job.kind}</span>
							<span class="cv-job-status" data-status={job.status}>{job.status}</span>
						</div>
					{:else}
						<span class="cv-jobs-empty">{t('canvas.noJobs')}</span>
					{/each}
				</div>
			{/if}
		</div>

		<button type="button" class="cv-top-btn" data-testid="canvas-add-stage" onclick={onAddStage}>
			{t('canvas.addStage')}
		</button>
		{#if canvas.project}
			<a class="cv-top-btn" href="/project/{canvas.project.id}/editor" data-testid="canvas-open-editor">
				{t('canvas.videoEditor')}
			</a>
		{/if}
		<button type="button" class="cv-top-btn" onclick={onTidy} disabled={tidying}>
			<Icon name="drag" size={13} />
			{t('canvas.tidy')}
		</button>
	</div>
</div>

<style>
	.cv-topbar {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 10px;
		padding: 8px 12px;
		background: var(--bg-surface);
		border-bottom: 1px solid var(--border);
		position: relative;
		z-index: 21;
		min-width: 0;
	}
	.cv-topbar-left,
	.cv-topbar-right {
		display: flex;
		align-items: center;
		gap: 6px;
		min-width: 0;
	}
	.cv-title-btn,
	.cv-title-input {
		font-size: 13px;
		font-weight: 650;
		color: var(--text-primary);
		background: transparent;
		border: 1px solid transparent;
		border-radius: 7px;
		padding: 4px 7px;
		max-width: 260px;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		cursor: text;
	}
	.cv-title-btn:hover {
		background: var(--bg-elevated);
	}
	.cv-title-input {
		background: var(--bg-elevated);
		border-color: var(--accent);
		outline: none;
		width: 220px;
	}
	.cv-chip {
		display: inline-flex;
		align-items: center;
		gap: 5px;
		height: 24px;
		padding: 0 8px;
		border-radius: 999px;
		font-size: 11px;
		font-weight: 600;
		text-decoration: none;
		white-space: nowrap;
	}
	.cv-chip-project {
		color: var(--text-primary);
		background: var(--bg-elevated);
		border: 1px solid var(--border);
	}
	.cv-chip-sandbox {
		color: var(--text-secondary);
		border: 1px dashed var(--border);
	}
	.cv-chip-btn,
	.cv-top-btn {
		display: inline-flex;
		align-items: center;
		gap: 5px;
		height: 26px;
		padding: 0 9px;
		border-radius: 8px;
		border: 1px solid var(--border);
		background: transparent;
		color: var(--text-secondary);
		font: inherit;
		font-size: 11.5px;
		font-weight: 600;
		cursor: pointer;
		text-decoration: none;
		white-space: nowrap;
	}
	.cv-chip-btn:hover:not(:disabled),
	.cv-top-btn:hover:not(:disabled) {
		color: var(--text-primary);
		background: var(--bg-elevated);
	}
	.cv-chip-btn:disabled,
	.cv-top-btn:disabled {
		opacity: 0.45;
		cursor: default;
	}
	.cv-link-select {
		height: 26px;
		max-width: 170px;
		border-radius: 8px;
		border: 1px solid var(--border);
		background: var(--bg-elevated);
		color: var(--text-primary);
		font: inherit;
		font-size: 11.5px;
	}
	.cv-sync-pill {
		display: inline-flex;
		align-items: center;
		gap: 5px;
		font-size: 11px;
		color: var(--text-muted);
		padding: 0 4px;
		white-space: nowrap;
	}
	.cv-sync-dot {
		width: 6px;
		height: 6px;
		border-radius: 50%;
		background: #34d399;
	}
	.cv-sync-pill.busy .cv-sync-dot {
		background: #f5b942;
		animation: cv-sync-pulse 1.1s ease-in-out infinite;
	}
	@keyframes cv-sync-pulse {
		50% {
			opacity: 0.35;
		}
	}
	.cv-jobs-wrap {
		position: relative;
	}
	.cv-jobs-pop {
		position: absolute;
		right: 0;
		top: 32px;
		z-index: 40;
		width: 250px;
		padding: 8px;
		background: var(--bg-elevated);
		border: 1px solid var(--border);
		border-radius: 10px;
		box-shadow: 0 14px 36px rgba(0, 0, 0, 0.45);
		display: flex;
		flex-direction: column;
		gap: 4px;
	}
	.cv-jobs-title {
		font-size: 10.5px;
		font-weight: 600;
		text-transform: uppercase;
		letter-spacing: 0.04em;
		color: var(--text-muted);
		padding: 2px 4px;
	}
	.cv-job-row {
		display: flex;
		align-items: center;
		gap: 7px;
		font-size: 11.5px;
		color: var(--text-secondary);
		padding: 3px 4px;
	}
	.cv-job-id {
		color: var(--text-primary);
		font-variant-numeric: tabular-nums;
	}
	.cv-job-kind {
		flex: 1;
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.cv-job-status {
		font-size: 10px;
		padding: 1px 6px;
		border-radius: 999px;
		background: var(--bg-surface);
	}
	.cv-job-status[data-status='running'],
	.cv-job-status[data-status='pending'] {
		color: #bae6fd;
	}
	.cv-job-status[data-status='failed'] {
		color: #fecaca;
	}
	.cv-jobs-empty {
		font-size: 11.5px;
		color: var(--text-muted);
		padding: 4px;
	}
</style>
