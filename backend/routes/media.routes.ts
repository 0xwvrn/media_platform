import express, { Router } from 'express';
import { mediaController } from '../controllers/media.controller.js';
import { authenticate } from '../middleware/auth.middleware.js';
import { validate } from '../middleware/validate.js';
import {
  initUploadSchema,
  completeUploadSchema,
} from '../schemas/media.schema.js';

const router = Router();

// Raw binary parser middleware specifically for chunk uploads (50MB max per chunk)
const rawBinaryParser = express.raw({
  type: 'application/octet-stream',
  limit: '50mb',
});

// All media endpoints require authentication
router.use(authenticate);

// Media listing and metadata
router.get('/', (req, res) => mediaController.listMedia(req, res));
router.get('/upload/:id/status', (req, res) =>
  mediaController.getUploadStatus(req, res)
);
router.get('/:id/stream', (req, res) =>
  mediaController.streamMedia(req, res)
);
router.delete('/:id', (req, res) =>
  mediaController.deleteMedia(req, res)
);

// Chunked Upload Pipeline Endpoints
router.post('/upload/init', validate(initUploadSchema), (req, res) =>
  mediaController.initUpload(req, res)
);
router.put('/upload/chunk', rawBinaryParser, (req, res) =>
  mediaController.uploadChunk(req, res)
);
router.post('/upload/complete', validate(completeUploadSchema), (req, res) =>
  mediaController.completeUpload(req, res)
);

export default router;
