<script lang="ts">
	/**
	 * One open editor session: owns the EditorStore, feeds the media bin from
	 * the project's queries (same query keys as the project page and Video
	 * stage, so the caches are shared), and guards against leaving with an
	 * unsaved edit.
	 */
	import { onMount } from 'svelte';
	import { goto } from '$app/navigation';
	import { toStore } from 'svelte/store';
	import { createQuery, useQueryClient } from '@tanstack/svelte-query';
	import { jobsApi, playgroundApi, projects, type Scene } from '$lib/api';
	import VideoEditorWorkbench from '$lib/components/editor/VideoEditorWorkbench.svelte';
	import Spinner from '$lib/components/ui/Spinner.svelte';
	import Button from '$lib/components/ui/Button.svelte';
	import { createEditorStore } from '$lib/editor/editorStore.svelte';
	import { assetBinItems, clipBinItems } from '$lib/editor/mediaBin';
	import { scriptCuesFromScenes } from '$lib/editor/scriptCues';
	import { t } from '$lib/i18n.svelte';
	import { toast } from '$lib/toast';
	import { stageApi } from '$lib/stage/api';

	interface Props {
		projectId: number;
	}

	let { projectId }: Props = $props();

	const client = useQueryClient();
	// The route keys this component on the project id (see +page.svelte), so the
	// store is built once per mount — the initial value is the only value.
	// svelte-ignore state_referenced_locally
	const editor = createEditorStore(projectId);
	let uploading = $state(false);

	const enabled = $derived(Number.isFinite(projectId) && projectId > 0);

	const projectQuery = createQuery(
		toStore(() => ({
			queryKey: ['project', projectId],
			queryFn: () => projects.get(projectId),
			enabled,
		})),
	);
	const scenesQuery = createQuery(
		toStore(() => ({
			queryKey: ['scenes', projectId],
			queryFn: () => projects.getScenes(projectId),
			enabled,
		})),
	);
	const assetsQuery = createQuery(
		toStore(() => ({
			queryKey: ['assets', projectId],
			queryFn: () => projects.getAssets(projectId),
			enabled,
		})),
	);
	const jobsQuery = createQuery(
		toStore(() => ({
			queryKey: ['jobs', projectId],
			queryFn: () => jobsApi.list(projectId),
			enabled,
		})),
	);
	const uploadsQuery = createQuery({
		queryKey: ['playground-uploads'],
		queryFn: playgroundApi.listUploads,
	});
	const capturesQuery = createQuery({
		queryKey: ['shot-captures-all'],
		queryFn: async () => {
			const comps = await stageApi.listCompositions();
			const pages = await Promise.all(comps.map((c) => stageApi.listCaptures(c.id)));
			return pages.flatMap((caps) => caps);
		},
	});

	const projectTitle = $derived($projectQuery.data?.title ?? 'Project');
	const scenes = $derived(($scenesQuery.data?.scenes ?? []) as Scene[]);
	const jobs = $derived($jobsQuery.data ?? []);

	/** Tab "Clips": rendered project clips in playback order + older takes. A
	 * clip already on the timeline shows its PROBED length there; the bin
	 * follows it instead of the planned `clips.duration_sec` (observed live:
	 * bin "6.0s" next to the timeline's "6.3s" for the same clip). */
	const binClips = $derived.by(() => {
		const probed = new Map<number, number>();
		for (const clip of editor.timeline.clips) {
			if (clip.clipId != null && clip.sourceDurationSec) {
				probed.set(clip.clipId, clip.sourceDurationSec);
			}
		}
		return clipBinItems(scenes, jobs).map((item) =>
			item.clipId != null && probed.has(item.clipId)
				? { ...item, durationSec: probed.get(item.clipId) }
				: item,
		);
	});
	/** Tab "Assets": project media, Library uploads, Build Scene captures. */
	const binAssets = $derived(
		assetBinItems({
			scenes,
			characters: $assetsQuery.data?.characters ?? [],
			locations: $assetsQuery.data?.locations ?? [],
			items: $assetsQuery.data?.items ?? [],
			uploads: ($uploadsQuery.data ?? []).filter((up) => up.kind !== 'document'),
			captures: ($capturesQuery.data ?? []).map((cap) => ({
				file_path: cap.file_path,
				kind: cap.kind,
				label: cap.label,
			})),
		}),
	);

	function close(): void {
		goto(`/project/${projectId}?stage=video`);
	}

	/** Upload → straight onto the timeline (opentv's Assets-tab flow). */
	async function handleUpload(files: FileList): Promise<void> {
		uploading = true;
		try {
			for (const file of Array.from(files)) {
				const res = await playgroundApi.upload(file);
				if (res.kind === 'document' || res.kind === 'model') continue;
				await editor.addMedia({
					id: `upload-${res.path}`,
					label: res.name,
					kind: res.kind,
					path: res.path,
				});
			}
			await client.invalidateQueries({ queryKey: ['playground-uploads'] });
		} catch (err) {
			toast.error(err instanceof Error ? err.message : String(err));
		} finally {
			uploading = false;
		}
	}

	/** "From Script": the script dialogue as cues, timed by the clips' real
	 * lengths where the timeline already knows them. */
	function handleImportScript(): void {
		const durationFor = (clipId: number): number | undefined =>
			editor.timeline.clips.find((c) => c.clipId === clipId)?.durationSec;
		const added = editor.importSubtitles(scriptCuesFromScenes(scenes, durationFor));
		if (added > 0) {
			toast.success(
				t('editor.addedToTimeline', { label: `${added} · ${t('editor.bin.subtitles')}` }),
			);
		} else {
			toast.info(t('editor.noSubtitles'));
		}
	}

	onMount(() => {
		void editor.load();
		// An unsaved edit must survive a refresh/close: the queue retries, so
		// only a pending or failed write trips the browser's own dialog.
		const guard = (event: BeforeUnloadEvent) => {
			if (editor.hasUnsavedChanges) {
				event.preventDefault();
				event.returnValue = '';
			}
		};
		window.addEventListener('beforeunload', guard);
		return () => {
			window.removeEventListener('beforeunload', guard);
			editor.dispose();
		};
	});
</script>

{#if !editor.loaded}
	<div class="session-state" role="status"><Spinner size="lg" /> {t('common.loading')}</div>
{:else if editor.loadError}
	<div class="session-state session-error" role="alert">
		<p>{t('editor.loadFailed')}</p>
		<p class="session-detail">{editor.loadError}</p>
		<Button variant="secondary" onclick={close}>{t('editor.close')}</Button>
	</div>
{:else}
	<VideoEditorWorkbench
		{editor}
		{projectTitle}
		clips={binClips}
		assets={binAssets}
		{uploading}
		onUpload={handleUpload}
		onImportScript={handleImportScript}
		onClose={close}
	/>
{/if}

<style>
	.session-state {
		display: flex;
		flex-direction: column;
		align-items: center;
		justify-content: center;
		gap: 12px;
		height: 100vh;
		color: var(--text-secondary);
		font-size: 14px;
	}
	.session-error {
		color: var(--text-primary);
	}
	.session-detail {
		max-width: 60ch;
		margin: 0;
		font-family: var(--font-mono);
		font-size: 12px;
		color: var(--error);
		word-break: break-word;
	}
</style>
