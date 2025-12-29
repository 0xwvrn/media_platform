-- AlterEnum
ALTER TYPE "MediaStatus" ADD VALUE 'REASSEMBLING';

-- DropForeignKey
ALTER TABLE "media" DROP CONSTRAINT "media_ownerId_fkey";

-- AlterTable
ALTER TABLE "media" ADD COLUMN     "chunkCount" INTEGER NOT NULL DEFAULT 1,
ADD COLUMN     "duration" DOUBLE PRECISION,
ADD COLUMN     "errorMessage" TEXT,
ADD COLUMN     "height" INTEGER,
ADD COLUMN     "uploadedChunks" INTEGER NOT NULL DEFAULT 0,
ADD COLUMN     "width" INTEGER,
ALTER COLUMN "status" SET DEFAULT 'UPLOADING';

-- CreateTable
CREATE TABLE "media_chunks" (
    "id" TEXT NOT NULL,
    "mediaId" TEXT NOT NULL,
    "chunkIndex" INTEGER NOT NULL,
    "byteStart" BIGINT NOT NULL,
    "byteEnd" BIGINT NOT NULL,
    "size" BIGINT NOT NULL,
    "storageKey" TEXT,
    "isUploaded" BOOLEAN NOT NULL DEFAULT false,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "media_chunks_pkey" PRIMARY KEY ("id")
);

-- CreateIndex
CREATE INDEX "media_chunks_mediaId_idx" ON "media_chunks"("mediaId");

-- CreateIndex
CREATE UNIQUE INDEX "media_chunks_mediaId_chunkIndex_key" ON "media_chunks"("mediaId", "chunkIndex");

-- AddForeignKey
ALTER TABLE "media" ADD CONSTRAINT "media_ownerId_fkey" FOREIGN KEY ("ownerId") REFERENCES "users"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "media_chunks" ADD CONSTRAINT "media_chunks_mediaId_fkey" FOREIGN KEY ("mediaId") REFERENCES "media"("id") ON DELETE CASCADE ON UPDATE CASCADE;
