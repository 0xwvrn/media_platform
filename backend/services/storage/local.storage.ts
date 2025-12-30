import fs from 'node:fs';
import fsp from 'node:fs/promises';
import path from 'node:path';
import { Readable, pipeline } from 'node:stream';
import { promisify } from 'node:util';
import type { StorageProvider } from './storage.interface.js';
import { env } from '../../config/env.js';

const streamPipeline = promisify(pipeline);

export class LocalStorageProvider implements StorageProvider {
  private baseDir: string;
  private chunksDir: string;
  private mediaDir: string;

  constructor(customBaseDir?: string) {
    this.baseDir = path.resolve(process.cwd(), customBaseDir || env.STORAGE_DIR);
    this.chunksDir = path.join(this.baseDir, 'chunks');
    this.mediaDir = path.join(this.baseDir, 'media');
    this.ensureDirs();
  }

  private ensureDirs(): void {
    if (!fs.existsSync(this.chunksDir)) {
      fs.mkdirSync(this.chunksDir, { recursive: true });
    }
    if (!fs.existsSync(this.mediaDir)) {
      fs.mkdirSync(this.mediaDir, { recursive: true });
    }
  }

  async saveChunk(
    mediaId: string,
    chunkIndex: number,
    chunkData: Buffer | Readable
  ): Promise<string> {
    const mediaChunkDir = path.join(this.chunksDir, mediaId);
    await fsp.mkdir(mediaChunkDir, { recursive: true });

    const chunkFileName = `chunk_${chunkIndex}.bin`;
    const chunkPath = path.join(mediaChunkDir, chunkFileName);
    const relativeKey = path.relative(this.baseDir, chunkPath);

    if (Buffer.isBuffer(chunkData)) {
      await fsp.writeFile(chunkPath, chunkData);
    } else {
      const writeStream = fs.createWriteStream(chunkPath);
      await streamPipeline(chunkData, writeStream);
    }

    return relativeKey;
  }

  async getChunkStream(storageKey: string): Promise<Readable> {
    const fullPath = path.isAbsolute(storageKey)
      ? storageKey
      : path.join(this.baseDir, storageKey);
    return fs.createReadStream(fullPath);
  }

  async reassembleFile(
    mediaId: string,
    chunkKeys: string[],
    filename: string
  ): Promise<{ filepath: string; totalBytes: bigint }> {
    const targetDir = path.join(this.mediaDir, mediaId);
    await fsp.mkdir(targetDir, { recursive: true });

    // Sanitize destination filename
    const safeFilename = filename.replace(/[^a-zA-Z0-9._-]/g, '_');
    const finalPath = path.join(targetDir, safeFilename);
    const writeStream = fs.createWriteStream(finalPath, { flags: 'w' });

    let totalBytes = 0n;

    for (const key of chunkKeys) {
      const chunkFullPath = path.isAbsolute(key)
        ? key
        : path.join(this.baseDir, key);

      const stat = await fsp.stat(chunkFullPath);
      totalBytes += BigInt(stat.size);

      await new Promise<void>((resolve, reject) => {
        const readStream = fs.createReadStream(chunkFullPath);
        readStream.pipe(writeStream, { end: false });
        readStream.on('end', () => resolve());
        readStream.on('error', (err) => reject(err));
      });
    }

    await new Promise<void>((resolve, reject) => {
      writeStream.end(() => resolve());
      writeStream.on('error', reject);
    });

    // Cleanup discrete chunks after successful reassembly
    try {
      const mediaChunkDir = path.join(this.chunksDir, mediaId);
      await fsp.rm(mediaChunkDir, { recursive: true, force: true });
    } catch {
      // Non-fatal if cleanup has minor issue
    }

    const relativeFinalPath = path.relative(this.baseDir, finalPath);
    return {
      filepath: relativeFinalPath,
      totalBytes,
    };
  }

  async getFileStream(
    filepath: string,
    range?: { start: number; end: number }
  ): Promise<{ stream: Readable; totalSize: number; start: number; end: number }> {
    const fullPath = path.isAbsolute(filepath)
      ? filepath
      : path.join(this.baseDir, filepath);

    const stat = await fsp.stat(fullPath);
    const totalSize = stat.size;

    if (range) {
      const start = Math.max(0, range.start);
      const end = Math.min(totalSize - 1, range.end);
      const stream = fs.createReadStream(fullPath, { start, end });
      return { stream, totalSize, start, end };
    }

    const stream = fs.createReadStream(fullPath);
    return { stream, totalSize, start: 0, end: totalSize - 1 };
  }

  async deleteMedia(mediaId: string, filepath?: string | null): Promise<void> {
    const mediaChunkDir = path.join(this.chunksDir, mediaId);
    await fsp.rm(mediaChunkDir, { recursive: true, force: true });

    if (filepath) {
      const fullPath = path.isAbsolute(filepath)
        ? filepath
        : path.join(this.baseDir, filepath);
      await fsp.rm(fullPath, { force: true });
    }

    const targetMediaDir = path.join(this.mediaDir, mediaId);
    await fsp.rm(targetMediaDir, { recursive: true, force: true });
  }
}

export const defaultStorage = new LocalStorageProvider();
