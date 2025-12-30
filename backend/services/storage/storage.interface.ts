import type { Readable } from 'node:stream';

export interface StorageProvider {
  /**
   * Stores a single binary chunk and returns an opaque storageKey
   * (e.g. disk relative path for local storage, or Discord message attachment ID for Discord CDN).
   */
  saveChunk(
    mediaId: string,
    chunkIndex: number,
    chunkData: Buffer | Readable
  ): Promise<string>;

  /**
   * Retrieves a readable stream for a specific stored chunk.
   */
  getChunkStream(storageKey: string): Promise<Readable>;

  /**
   * Atomically reassembles chunks in ordered sequence into the final storage destination.
   */
  reassembleFile(
    mediaId: string,
    chunkKeys: string[],
    filename: string
  ): Promise<{ filepath: string; totalBytes: bigint }>;

  /**
   * Streams the assembled media file, supporting HTTP range requests for zero-loss playback.
   */
  getFileStream(
    filepath: string,
    range?: { start: number; end: number }
  ): Promise<{ stream: Readable; totalSize: number; start: number; end: number }>;

  /**
   * Deletes all chunks and final file associated with mediaId.
   */
  deleteMedia(mediaId: string, filepath?: string | null): Promise<void>;
}
