import type { Request, Response } from 'express';
import { mediaService } from '../services/media.service.js';

export class MediaController {
  async initUpload(req: Request, res: Response) {
    try {
      const userId = (req as any).user.userId;
      const result = await mediaService.initUpload(userId, req.body);
      res.status(201).json({
        status: 'success',
        data: result,
      });
    } catch (err: any) {
      res.status(400).json({
        status: 'error',
        message: err.message || 'Failed to initialize upload',
      });
    }
  }

  async uploadChunk(req: Request, res: Response) {
    try {
      const userId = (req as any).user.userId;
      const mediaId = req.headers['x-media-id'] as string;
      const chunkIndexStr = req.headers['x-chunk-index'] as string;

      if (!mediaId || chunkIndexStr === undefined) {
        res.status(400).json({
          status: 'error',
          message: 'Missing x-media-id or x-chunk-index headers',
        });
        return;
      }

      const chunkIndex = parseInt(chunkIndexStr, 10);
      const chunkBuffer = req.body;

      if (!Buffer.isBuffer(chunkBuffer) || chunkBuffer.length === 0) {
        res.status(400).json({
          status: 'error',
          message: 'Chunk binary payload required in request body',
        });
        return;
      }

      const result = await mediaService.uploadChunk({
        userId,
        mediaId,
        chunkIndex,
        chunkBuffer,
      });

      res.status(200).json({
        status: 'success',
        data: result,
      });
    } catch (err: any) {
      res.status(400).json({
        status: 'error',
        message: err.message || 'Chunk upload failed',
      });
    }
  }

  async completeUpload(req: Request, res: Response) {
    try {
      const userId = (req as any).user.userId;
      const { mediaId } = req.body;
      const result = await mediaService.completeUpload(userId, mediaId);
      res.status(200).json({
        status: 'success',
        data: result,
      });
    } catch (err: any) {
      res.status(400).json({
        status: 'error',
        message: err.message || 'Failed to complete and reassemble upload',
      });
    }
  }

  async getUploadStatus(req: Request, res: Response) {
    try {
      const userId = (req as any).user.userId;
      const mediaId = Array.isArray(req.params.id) ? req.params.id[0] : req.params.id;
      const result = await mediaService.getUploadStatus(userId, mediaId);
      res.status(200).json({
        status: 'success',
        data: result,
      });
    } catch (err: any) {
      res.status(404).json({
        status: 'error',
        message: err.message || 'Media session not found',
      });
    }
  }

  async listMedia(req: Request, res: Response) {
    try {
      const userId = (req as any).user.userId;
      const items = await mediaService.listUserMedia(userId);
      res.status(200).json({
        status: 'success',
        data: items,
      });
    } catch (err: any) {
      res.status(500).json({
        status: 'error',
        message: err.message || 'Failed to list media',
      });
    }
  }

  async streamMedia(req: Request, res: Response) {
    try {
      const userId = (req as any).user.userId;
      const mediaId = Array.isArray(req.params.id) ? req.params.id[0] : req.params.id;
      const range = req.headers.range;

      const mediaStream = await mediaService.getMediaStream(
        userId,
        mediaId,
        range
      );

      res.setHeader('Accept-Ranges', 'bytes');
      res.setHeader('Content-Type', mediaStream.mimeType);

      if (mediaStream.isPartial) {
        res.status(206);
        res.setHeader(
          'Content-Range',
          `bytes ${mediaStream.start}-${mediaStream.end}/${mediaStream.totalSize}`
        );
        res.setHeader(
          'Content-Length',
          mediaStream.end - mediaStream.start + 1
        );
      } else {
        res.status(200);
        res.setHeader('Content-Length', mediaStream.totalSize);
      }

      mediaStream.stream.pipe(res);
    } catch (err: any) {
      res.status(404).json({
        status: 'error',
        message: err.message || 'Media not found',
      });
    }
  }

  async deleteMedia(req: Request, res: Response) {
    try {
      const userId = (req as any).user.userId;
      const mediaId = Array.isArray(req.params.id) ? req.params.id[0] : req.params.id;
      const result = await mediaService.deleteMedia(userId, mediaId);
      res.status(200).json({
        status: 'success',
        data: result,
      });
    } catch (err: any) {
      res.status(400).json({
        status: 'error',
        message: err.message || 'Failed to delete media',
      });
    }
  }
}

export const mediaController = new MediaController();
