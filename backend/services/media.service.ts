import { prisma } from '../config/db.js';
import { defaultStorage } from './storage/local.storage.js';
import type { InitUploadInput } from '../schemas/media.schema.js';

export class MediaService {
  async initUpload(userId: string, input: InitUploadInput) {
    const sanitized = input.filename.replace(/[^a-zA-Z0-9._-]/g, '_');

    // Create media session in UPLOADING status
    const media = await prisma.media.create({
      data: {
        ownerId: userId,
        originalFilename: input.filename,
        sanitizedFilename: sanitized,
        mimeType: input.mimeType,
        totalSize: BigInt(input.totalSize),
        chunkCount: input.chunkCount,
        uploadedChunks: 0,
        status: 'UPLOADING',
      },
    });

    // Create pending chunk records
    const chunkPromises = [];
    for (let i = 0; i < input.chunkCount; i++) {
      const byteStart = BigInt(i * input.chunkSize);
      const byteEnd = BigInt(
        Math.min((i + 1) * input.chunkSize - 1, input.totalSize - 1)
      );
      const size = byteEnd - byteStart + 1n;

      chunkPromises.push(
        prisma.mediaChunk.create({
          data: {
            mediaId: media.id,
            chunkIndex: i,
            byteStart,
            byteEnd,
            size,
            isUploaded: false,
          },
        })
      );
    }
    await Promise.all(chunkPromises);

    return {
      mediaId: media.id,
      originalFilename: media.originalFilename,
      chunkCount: media.chunkCount,
      totalSize: Number(media.totalSize),
      status: media.status,
    };
  }

  async uploadChunk(params: {
    userId: string;
    mediaId: string;
    chunkIndex: number;
    chunkBuffer: Buffer;
  }) {
    const { userId, mediaId, chunkIndex, chunkBuffer } = params;

    const media = await prisma.media.findFirst({
      where: { id: mediaId, ownerId: userId },
    });

    if (!media) {
      throw new Error('Media not found or unauthorized');
    }

    if (media.status !== 'UPLOADING') {
      throw new Error(`Cannot upload chunk. Media is in status: ${media.status}`);
    }

    // Save binary segment to storage
    const storageKey = await defaultStorage.saveChunk(
      mediaId,
      chunkIndex,
      chunkBuffer
    );

    // Update chunk metadata atomically
    await prisma.$transaction(async (tx) => {
      const existingChunk = await tx.mediaChunk.findUnique({
        where: {
          mediaId_chunkIndex: {
            mediaId,
            chunkIndex,
          },
        },
      });

      const wasAlreadyUploaded = existingChunk?.isUploaded ?? false;

      await tx.mediaChunk.update({
        where: {
          mediaId_chunkIndex: {
            mediaId,
            chunkIndex,
          },
        },
        data: {
          isUploaded: true,
          storageKey,
          size: BigInt(chunkBuffer.length),
        },
      });

      if (!wasAlreadyUploaded) {
        await tx.media.update({
          where: { id: mediaId },
          data: {
            uploadedChunks: {
              increment: 1,
            },
          },
        });
      }
    });

    const updatedMedia = await prisma.media.findUnique({
      where: { id: mediaId },
      select: { uploadedChunks: true, chunkCount: true },
    });

    return {
      mediaId,
      chunkIndex,
      uploadedChunks: updatedMedia?.uploadedChunks ?? 0,
      chunkCount: updatedMedia?.chunkCount ?? 0,
      isComplete:
        (updatedMedia?.uploadedChunks ?? 0) >= (updatedMedia?.chunkCount ?? 1),
    };
  }

  async completeUpload(userId: string, mediaId: string) {
    const media = await prisma.media.findFirst({
      where: { id: mediaId, ownerId: userId },
      include: {
        chunks: {
          orderBy: { chunkIndex: 'asc' },
        },
      },
    });

    if (!media) {
      throw new Error('Media not found or unauthorized');
    }

    // Check that all chunks are uploaded
    const missingChunks = media.chunks.filter((c) => !c.isUploaded || !c.storageKey);
    if (missingChunks.length > 0) {
      throw new Error(
        `Upload incomplete. Missing ${missingChunks.length} chunks.`
      );
    }

    // Set status to REASSEMBLING
    await prisma.media.update({
      where: { id: mediaId },
      data: { status: 'REASSEMBLING' },
    });

    try {
      const chunkKeys = media.chunks.map((c) => c.storageKey as string);
      const { filepath, totalBytes } = await defaultStorage.reassembleFile(
        mediaId,
        chunkKeys,
        media.originalFilename
      );

      const finalMedia = await prisma.media.update({
        where: { id: mediaId },
        data: {
          filepath,
          totalSize: totalBytes,
          status: 'READY',
        },
      });

      return {
        id: finalMedia.id,
        originalFilename: finalMedia.originalFilename,
        mimeType: finalMedia.mimeType,
        totalSize: Number(finalMedia.totalSize),
        status: finalMedia.status,
        filepath: finalMedia.filepath,
        createdAt: finalMedia.createdAt,
      };
    } catch (err: any) {
      await prisma.media.update({
        where: { id: mediaId },
        data: {
          status: 'FAILED',
          errorMessage: err.message || 'Stream reassembly failed',
        },
      });
      throw err;
    }
  }

  async getUploadStatus(userId: string, mediaId: string) {
    const media = await prisma.media.findFirst({
      where: { id: mediaId, ownerId: userId },
      include: {
        chunks: {
          select: { chunkIndex: true, isUploaded: true },
          orderBy: { chunkIndex: 'asc' },
        },
      },
    });

    if (!media) {
      throw new Error('Media session not found');
    }

    const missingChunkIndexes = media.chunks
      .filter((c) => !c.isUploaded)
      .map((c) => c.chunkIndex);

    return {
      mediaId: media.id,
      originalFilename: media.originalFilename,
      status: media.status,
      chunkCount: media.chunkCount,
      uploadedChunks: media.uploadedChunks,
      missingChunkIndexes,
    };
  }

  async listUserMedia(userId: string) {
    const items = await prisma.media.findMany({
      where: { ownerId: userId },
      orderBy: { createdAt: 'desc' },
    });

    return items.map((m) => ({
      id: m.id,
      originalFilename: m.originalFilename,
      mimeType: m.mimeType,
      totalSize: Number(m.totalSize),
      status: m.status,
      filepath: m.filepath,
      createdAt: m.createdAt,
      updatedAt: m.updatedAt,
    }));
  }

  async getMediaStream(userId: string, mediaId: string, rangeHeader?: string) {
    const media = await prisma.media.findFirst({
      where: { id: mediaId, ownerId: userId },
    });

    if (!media || !media.filepath) {
      throw new Error('Media file not found or still processing');
    }

    let range: { start: number; end: number } | undefined;
    if (rangeHeader) {
      const match = rangeHeader.match(/bytes=(\d+)-(\d*)/);
      if (match) {
        const start = parseInt(match[1], 10);
        const end = match[2] ? parseInt(match[2], 10) : Number(media.totalSize) - 1;
        range = { start, end };
      }
    }

    const { stream, totalSize, start, end } = await defaultStorage.getFileStream(
      media.filepath,
      range
    );

    return {
      stream,
      mimeType: media.mimeType,
      totalSize,
      start,
      end,
      isPartial: !!range,
    };
  }

  async deleteMedia(userId: string, mediaId: string) {
    const media = await prisma.media.findFirst({
      where: { id: mediaId, ownerId: userId },
    });

    if (!media) {
      throw new Error('Media not found');
    }

    await defaultStorage.deleteMedia(mediaId, media.filepath);
    await prisma.media.delete({ where: { id: mediaId } });
    return { success: true };
  }
}

export const mediaService = new MediaService();
