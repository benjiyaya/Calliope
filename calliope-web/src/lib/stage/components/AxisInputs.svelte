<script lang="ts">
	interface Props {
		value: [number, number, number];
		step?: number;
		onchange: (value: [number, number, number]) => void;
	}

	let { value, step = 0.1, onchange }: Props = $props();

	const tags = ['X', 'Y', 'Z'];

	function commit(index: number, raw: string) {
		const parsed = Number(raw);
		if (!Number.isFinite(parsed)) return;
		const next: [number, number, number] = [value[0], value[1], value[2]];
		next[index] = parsed;
		onchange(next);
	}

	function shown(v: number): string {
		return String(Math.round(v * 1000) / 1000);
	}
</script>

<div class="otv-d3d-xyz-grid">
	{#each value as part, index (index)}
		<label class="otv-d3d-xyz-cell">
			<span class="otv-d3d-xyz-tag">{tags[index]}</span>
			<input
				class="otv-d3d-num-input"
				type="number"
				{step}
				value={shown(part)}
				onchange={(e) => commit(index, e.currentTarget.value)}
			/>
		</label>
	{/each}
</div>
