/**
 * Director Desk → canvas sync helpers.
 *
 * A canvas "3D Stage" card is an `entity` node with `entity_type='stage'` and
 * `entity_id=<composition id>`. Captures taken in the desk (Sync All Cams, the
 * A→B recording, or a per-camera capture) become artifact cards on the canvas
 * wired from the stage card with a `data` edge (role image / video).
 */
import { canvasApi } from '$lib/api';

export function blobToDataUrl(blob: Blob): Promise<string> {
	return new Promise((resolve, reject) => {
		const reader = new FileReader();
		reader.onload = () => resolve(String(reader.result));
		reader.onerror = () => reject(reader.error ?? new Error('Could not read blob'));
		reader.readAsDataURL(blob);
	});
}

export async function resolveStageNodeId(
	canvasId: number,
	compositionId: number,
): Promise<number | null> {
	try {
		const graph = await canvasApi.get(canvasId);
		const node = graph.nodes.find(
			(n) => n.type === 'entity' && n.entity_type === 'stage' && n.entity_id === compositionId,
		);
		return node ? node.id : null;
	} catch {
		return null;
	}
}

export async function postStageArtifact(
	canvasId: number,
	stageNodeId: number | null,
	options: {
		kind: 'image' | 'video';
		title: string;
		artifactPath: string;
		dstRole: string;
		x?: number;
		y?: number;
	},
): Promise<number | null> {
	try {
		const node = await canvasApi.createNode(canvasId, {
			type: options.kind,
			title: options.title.slice(0, 200),
			artifact_path: options.artifactPath,
			...(options.x !== undefined ? { x: options.x } : {}),
			...(options.y !== undefined ? { y: options.y } : {}),
		});
		if (stageNodeId != null) {
			try {
				await canvasApi.createEdge(canvasId, {
					src_node_id: stageNodeId,
					dst_node_id: node.id,
					kind: 'data',
					dst_role: options.dstRole,
				});
			} catch {
				/* the artifact card still exists without its wire */
			}
		}
		return node.id;
	} catch {
		return null;
	}
}
