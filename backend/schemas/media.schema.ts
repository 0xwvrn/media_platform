import { z } from 'zod';

export const initUploadSchema = z.object({
  body: z.object({
    filename: z.string().min(1).max(255),
    totalSize: z.number().positive(),
    mimeType: z.string().min(1),
    chunkCount: z.number().int().positive(),
    chunkSize: z.number().int().positive(),
  }),
});

export const completeUploadSchema = z.object({
  body: z.object({
    mediaId: z.string().uuid(),
  }),
});

export type InitUploadInput = z.infer<typeof initUploadSchema>['body'];
export type CompleteUploadInput = z.infer<typeof completeUploadSchema>['body'];
