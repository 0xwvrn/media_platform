import React, { useState, useEffect, useRef } from 'react';
import { useAuth } from '../context/AuthContext';
import { apiClient } from '../api/client';
import {
  Upload,
  FileVideo,
  FileAudio,
  File as FileIcon,
  CheckCircle,
  AlertCircle,
  Play,
  Pause,
  Trash2,
  LogOut,
  Loader2,
} from '../components/Icon';

interface MediaItem {
  id: string;
  originalFilename: string;
  mimeType: string;
  totalSize: number;
  status: 'UPLOADING' | 'REASSEMBLING' | 'PROCESSING' | 'READY' | 'FAILED';
  filepath: string | null;
  createdAt: string;
  updatedAt: string;
}

export const HomePage: React.FC = () => {
  const { user, token, logout } = useAuth();
  const [mediaList, setMediaList] = useState<MediaItem[]>([]);
  const [loadingMedia, setLoadingMedia] = useState(false);
  const [activePreview, setActivePreview] = useState<MediaItem | null>(null);

  // Upload State
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [chunkSizeMB, setChunkSizeMB] = useState<number>(5);
  const [uploadMediaId, setUploadMediaId] = useState<string | null>(null);
  const [uploadStatus, setUploadStatus] = useState<
    'idle' | 'uploading' | 'paused' | 'reassembling' | 'done' | 'error'
  >('idle');
  const [uploadProgress, setUploadProgress] = useState<{
    currentChunk: number;
    totalChunks: number;
    uploadedBytes: number;
    totalBytes: number;
  }>({ currentChunk: 0, totalChunks: 0, uploadedBytes: 0, totalBytes: 0 });
  const [uploadError, setUploadError] = useState<string | null>(null);

  const isPausedRef = useRef(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  // Fetch Media List
  const fetchMedia = async () => {
    try {
      setLoadingMedia(true);
      const res = await apiClient.get<MediaItem[]>('/media');
      if (res.data) {
        setMediaList(res.data);
      }
    } catch (err: any) {
      console.error('Failed to fetch media library:', err);
    } finally {
      setLoadingMedia(false);
    }
  };

  useEffect(() => {
    fetchMedia();
  }, []);

  const formatBytes = (bytes: number) => {
    if (bytes === 0) return '0 B';
    const k = 1024;
    const sizes = ['B', 'KB', 'MB', 'GB', 'TB'];
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    return parseFloat((bytes / Math.pow(k, i)).toFixed(2)) + ' ' + sizes[i];
  };

  const handleFileSelect = (e: React.ChangeEvent<HTMLInputElement>) => {
    if (e.target.files && e.target.files[0]) {
      setSelectedFile(e.target.files[0]);
      setUploadStatus('idle');
      setUploadMediaId(null);
      setUploadError(null);
      setUploadProgress({
        currentChunk: 0,
        totalChunks: 0,
        uploadedBytes: 0,
        totalBytes: e.target.files[0].size,
      });
    }
  };

  // Resumable Chunked Upload Execution
  const startOrResumeUpload = async () => {
    if (!selectedFile) return;

    isPausedRef.current = false;
    setUploadStatus('uploading');
    setUploadError(null);

    const chunkSize = chunkSizeMB * 1024 * 1024;
    const totalSize = selectedFile.size;
    const totalChunks = Math.ceil(totalSize / chunkSize);

    try {
      let currentMediaId = uploadMediaId;
      let missingChunks: number[] = [];

      if (!currentMediaId) {
        // Step 1: Initialize session
        const initRes = await apiClient.post('/media/upload/init', {
          filename: selectedFile.name,
          totalSize,
          mimeType: selectedFile.type || 'application/octet-stream',
          chunkCount: totalChunks,
          chunkSize,
        });

        currentMediaId = initRes.data.mediaId;
        setUploadMediaId(currentMediaId);
        missingChunks = Array.from({ length: totalChunks }, (_, i) => i);
      } else {
        // Query server for remaining chunks to resume smoothly
        const statusRes = await apiClient.get(
          `/media/upload/${currentMediaId}/status`
        );
        missingChunks = statusRes.data.missingChunkIndexes || [];
      }

      // Step 2: Upload remaining chunks sequentially with pause tolerance
      for (const chunkIndex of missingChunks) {
        if (isPausedRef.current) {
          setUploadStatus('paused');
          return;
        }

        const start = chunkIndex * chunkSize;
        const end = Math.min(start + chunkSize, totalSize);
        const chunkBlob = selectedFile.slice(start, end);

        // Update UI progress
        setUploadProgress({
          currentChunk: chunkIndex + 1,
          totalChunks,
          uploadedBytes: start,
          totalBytes: totalSize,
        });

        // Send raw binary segment
        await apiClient.put(
          '/media/upload/chunk',
          chunkBlob,
          {
            headers: {
              'Content-Type': 'application/octet-stream',
              'x-media-id': currentMediaId!,
              'x-chunk-index': String(chunkIndex),
            },
          }
        );

        setUploadProgress({
          currentChunk: chunkIndex + 1,
          totalChunks,
          uploadedBytes: end,
          totalBytes: totalSize,
        });
      }

      if (isPausedRef.current) {
        setUploadStatus('paused');
        return;
      }

      // Step 3: Trigger zero-loss stream reassembly
      setUploadStatus('reassembling');
      await apiClient.post('/media/upload/complete', {
        mediaId: currentMediaId,
      });

      setUploadStatus('done');
      fetchMedia();
    } catch (err: any) {
      setUploadStatus('error');
      setUploadError(err.message || 'Upload interrupted');
    }
  };

  const pauseUpload = () => {
    isPausedRef.current = true;
    setUploadStatus('paused');
  };

  const resetUpload = () => {
    isPausedRef.current = false;
    setSelectedFile(null);
    setUploadMediaId(null);
    setUploadStatus('idle');
    setUploadError(null);
    if (fileInputRef.current) {
      fileInputRef.current.value = '';
    }
  };

  const handleDeleteMedia = async (mediaId: string) => {
    if (!confirm('Are you sure you want to delete this media file?')) return;
    try {
      await apiClient.delete(`/media/${mediaId}`);
      if (activePreview?.id === mediaId) {
        setActivePreview(null);
      }
      fetchMedia();
    } catch (err: any) {
      alert(err.message || 'Failed to delete file');
    }
  };

  const getMediaIcon = (mimeType: string) => {
    if (mimeType.startsWith('video/')) {
      return <FileVideo className="h-5 w-5 text-indigo-400" />;
    }
    if (mimeType.startsWith('audio/')) {
      return <FileAudio className="h-5 w-5 text-emerald-400" />;
    }
    return <FileIcon className="h-5 w-5 text-zinc-400" />;
  };

  const progressPercent =
    uploadProgress.totalBytes > 0
      ? Math.min(
          100,
          Math.round(
            (uploadProgress.uploadedBytes / uploadProgress.totalBytes) * 100
          )
        )
      : 0;

  return (
    <div className="min-h-screen bg-zinc-950 text-zinc-100 selection:bg-zinc-800">
      {/* Navigation Header */}
      <header className="border-b border-zinc-800/80 bg-zinc-900/40 backdrop-blur sticky top-0 z-20">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-6 py-3.5">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg border border-zinc-700 bg-zinc-800 font-mono text-xs font-bold">
              AG
            </div>
            <div>
              <div className="flex items-center gap-2">
                <span className="text-sm font-semibold text-zinc-100">
                  Media Processing Platform
                </span>
                <span className="rounded-full border border-zinc-700 bg-zinc-800 px-2 py-0.5 text-[10px] font-mono text-zinc-400">
                  Phase 1: Local Disk Blob Store
                </span>
              </div>
              <p className="text-[11px] text-zinc-500">
                High-throughput discrete chunked uploads with zero-loss reassembly
              </p>
            </div>
          </div>

          <div className="flex items-center gap-4">
            <div className="text-right">
              <div className="text-xs font-medium text-zinc-200">
                {user?.username}
              </div>
              <div className="text-[10px] text-zinc-500">{user?.email}</div>
            </div>
            <button
              onClick={logout}
              title="Sign Out"
              className="flex items-center gap-1.5 rounded-lg border border-zinc-800 bg-zinc-900/60 px-3 py-1.5 text-xs text-zinc-400 transition hover:border-zinc-700 hover:text-zinc-200"
            >
              <LogOut className="h-3.5 w-3.5" />
              <span>Logout</span>
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-6xl px-6 py-8 space-y-8">
        {/* Upload Card */}
        <section className="rounded-2xl border border-zinc-800/80 bg-zinc-900/30 p-6 backdrop-blur">
          <div className="flex items-center justify-between pb-4 border-b border-zinc-800/60">
            <div>
              <h2 className="text-sm font-semibold text-zinc-100">
                Resumable Chunked File Upload
              </h2>
              <p className="text-xs text-zinc-500">
                Large binary streams split into discrete segments with atomic PostgreSQL state tracking.
              </p>
            </div>
            <div className="flex items-center gap-2 text-xs text-zinc-400">
              <span>Segment Size:</span>
              <select
                disabled={uploadStatus === 'uploading'}
                value={chunkSizeMB}
                onChange={(e) => setChunkSizeMB(Number(e.target.value))}
                className="rounded-lg border border-zinc-800 bg-zinc-950 px-2.5 py-1 text-xs text-zinc-200 focus:outline-none focus:border-zinc-700"
              >
                <option value={2}>2 MB per chunk</option>
                <option value={5}>5 MB per chunk (Default)</option>
                <option value={10}>10 MB per chunk</option>
              </select>
            </div>
          </div>

          <div className="mt-6">
            {!selectedFile ? (
              <label className="flex flex-col items-center justify-center rounded-xl border border-dashed border-zinc-700/80 bg-zinc-950/40 p-10 cursor-pointer transition hover:border-zinc-500 hover:bg-zinc-900/30">
                <input
                  ref={fileInputRef}
                  type="file"
                  onChange={handleFileSelect}
                  className="hidden"
                />
                <div className="flex h-12 w-12 items-center justify-center rounded-xl border border-zinc-800 bg-zinc-900 text-zinc-400 mb-3">
                  <Upload className="h-6 w-6" />
                </div>
                <span className="text-sm font-medium text-zinc-200">
                  Select or drop a media file to begin upload
                </span>
                <span className="text-xs text-zinc-500 mt-1">
                  Supports MP4, WebM, MP3, WAV, MKV, or any binary media stream
                </span>
              </label>
            ) : (
              <div className="space-y-4">
                <div className="flex items-center justify-between rounded-xl border border-zinc-800 bg-zinc-950 p-4">
                  <div className="flex items-center gap-3">
                    <div className="flex h-10 w-10 items-center justify-center rounded-lg border border-zinc-800 bg-zinc-900">
                      {getMediaIcon(selectedFile.type)}
                    </div>
                    <div>
                      <div className="text-sm font-medium text-zinc-200">
                        {selectedFile.name}
                      </div>
                      <div className="text-xs text-zinc-500">
                        {formatBytes(selectedFile.size)} •{' '}
                        {selectedFile.type || 'binary/stream'} • ~
                        {Math.ceil(
                          selectedFile.size / (chunkSizeMB * 1024 * 1024)
                        )}{' '}
                        chunks
                      </div>
                    </div>
                  </div>

                  <div className="flex items-center gap-2">
                    {uploadStatus === 'idle' && (
                      <button
                        onClick={startOrResumeUpload}
                        className="flex items-center gap-1.5 rounded-lg bg-zinc-100 px-4 py-2 text-xs font-semibold text-zinc-950 hover:bg-zinc-200 transition"
                      >
                        <Play className="h-3.5 w-3.5" />
                        <span>Start Upload</span>
                      </button>
                    )}

                    {uploadStatus === 'uploading' && (
                      <button
                        onClick={pauseUpload}
                        className="flex items-center gap-1.5 rounded-lg border border-amber-800/80 bg-amber-950/40 px-3.5 py-2 text-xs font-semibold text-amber-300 hover:bg-amber-900/60 transition"
                      >
                        <Pause className="h-3.5 w-3.5" />
                        <span>Pause</span>
                      </button>
                    )}

                    {uploadStatus === 'paused' && (
                      <button
                        onClick={startOrResumeUpload}
                        className="flex items-center gap-1.5 rounded-lg bg-zinc-100 px-4 py-2 text-xs font-semibold text-zinc-950 hover:bg-zinc-200 transition"
                      >
                        <Play className="h-3.5 w-3.5" />
                        <span>Resume Upload</span>
                      </button>
                    )}

                    <button
                      onClick={resetUpload}
                      disabled={uploadStatus === 'uploading'}
                      className="rounded-lg border border-zinc-800 px-3 py-2 text-xs text-zinc-400 hover:text-zinc-200 hover:border-zinc-700 transition disabled:opacity-40"
                    >
                      Cancel
                    </button>
                  </div>
                </div>

                {/* Progress & Telemetry */}
                {uploadStatus !== 'idle' && (
                  <div className="rounded-xl border border-zinc-800 bg-zinc-950/60 p-4 space-y-2">
                    <div className="flex items-center justify-between text-xs">
                      <div className="flex items-center gap-2">
                        {uploadStatus === 'uploading' && (
                          <span className="flex items-center gap-1.5 text-indigo-400">
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            Uploading chunk {uploadProgress.currentChunk} of{' '}
                            {uploadProgress.totalChunks}...
                          </span>
                        )}
                        {uploadStatus === 'paused' && (
                          <span className="text-amber-400">
                            Upload paused. Session preserved in PostgreSQL.
                          </span>
                        )}
                        {uploadStatus === 'reassembling' && (
                          <span className="flex items-center gap-1.5 text-cyan-400">
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            Zero-loss byte-range reassembly in progress...
                          </span>
                        )}
                        {uploadStatus === 'done' && (
                          <span className="flex items-center gap-1.5 text-emerald-400">
                            <CheckCircle className="h-3.5 w-3.5" />
                            File successfully uploaded and stored on disk!
                          </span>
                        )}
                        {uploadStatus === 'error' && (
                          <span className="flex items-center gap-1.5 text-red-400">
                            <AlertCircle className="h-3.5 w-3.5" />
                            {uploadError}
                          </span>
                        )}
                      </div>
                      <div className="font-mono text-zinc-400">
                        {formatBytes(uploadProgress.uploadedBytes)} /{' '}
                        {formatBytes(uploadProgress.totalBytes)} ({progressPercent}%)
                      </div>
                    </div>

                    <div className="h-2 w-full overflow-hidden rounded-full bg-zinc-800">
                      <div
                        className={`h-full transition-all duration-300 ${
                          uploadStatus === 'done'
                            ? 'bg-emerald-500'
                            : uploadStatus === 'paused'
                            ? 'bg-amber-500'
                            : uploadStatus === 'error'
                            ? 'bg-red-500'
                            : 'bg-indigo-500'
                        }`}
                        style={{ width: `${progressPercent}%` }}
                      />
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>
        </section>

        {/* Media Preview Modal / Inline Player */}
        {activePreview && (
          <section className="rounded-2xl border border-zinc-800/80 bg-zinc-900/40 p-6 backdrop-blur space-y-4">
            <div className="flex items-center justify-between border-b border-zinc-800/60 pb-3">
              <div className="flex items-center gap-2">
                {getMediaIcon(activePreview.mimeType)}
                <span className="text-sm font-semibold text-zinc-200">
                  {activePreview.originalFilename}
                </span>
                <span className="rounded border border-zinc-700 bg-zinc-800 px-2 py-0.5 text-[10px] text-zinc-400">
                  HTTP 206 Partial Stream
                </span>
              </div>
              <button
                onClick={() => setActivePreview(null)}
                className="text-xs text-zinc-500 hover:text-zinc-300"
              >
                Close Preview ✕
              </button>
            </div>

            <div className="overflow-hidden rounded-xl border border-zinc-800 bg-black flex items-center justify-center max-h-[440px]">
              {activePreview.mimeType.startsWith('video/') ? (
                <video
                  controls
                  autoPlay
                  className="w-full max-h-[440px]"
                  src={`/api/media/${activePreview.id}/stream?token=${token}`}
                />
              ) : activePreview.mimeType.startsWith('audio/') ? (
                <div className="p-8 w-full">
                  <audio
                    controls
                    autoPlay
                    className="w-full"
                    src={`/api/media/${activePreview.id}/stream?token=${token}`}
                  />
                </div>
              ) : (
                <div className="p-8 text-center text-zinc-500 text-xs">
                  Streaming preview is available for video and audio formats.
                </div>
              )}
            </div>
          </section>
        )}

        {/* Media Library */}
        <section className="rounded-2xl border border-zinc-800/80 bg-zinc-900/30 p-6 backdrop-blur">
          <div className="flex items-center justify-between pb-4 border-b border-zinc-800/60">
            <div>
              <h2 className="text-sm font-semibold text-zinc-100">
                Media Library ({mediaList.length})
              </h2>
              <p className="text-xs text-zinc-500">
                Stored media assets indexed in PostgreSQL and stored in the local disk directory.
              </p>
            </div>
            <button
              onClick={fetchMedia}
              disabled={loadingMedia}
              className="rounded-lg border border-zinc-800 bg-zinc-900/60 px-3 py-1.5 text-xs text-zinc-300 hover:bg-zinc-800 transition"
            >
              {loadingMedia ? 'Refreshing...' : 'Refresh'}
            </button>
          </div>

          <div className="mt-4">
            {mediaList.length === 0 ? (
              <div className="py-12 text-center text-xs text-zinc-500">
                No media files uploaded yet. Upload your first file above.
              </div>
            ) : (
              <div className="divide-y divide-zinc-800/60">
                {mediaList.map((item) => (
                  <div
                    key={item.id}
                    className="flex items-center justify-between py-3.5 hover:bg-zinc-900/30 px-2 rounded-lg transition"
                  >
                    <div className="flex items-center gap-3">
                      <div className="flex h-9 w-9 items-center justify-center rounded-lg border border-zinc-800 bg-zinc-900">
                        {getMediaIcon(item.mimeType)}
                      </div>
                      <div>
                        <div className="text-xs font-medium text-zinc-200">
                          {item.originalFilename}
                        </div>
                        <div className="flex items-center gap-2 text-[10px] text-zinc-500">
                          <span>{formatBytes(item.totalSize)}</span>
                          <span>•</span>
                          <span>{item.mimeType}</span>
                          <span>•</span>
                          <span>
                            {new Date(item.createdAt).toLocaleDateString()}
                          </span>
                        </div>
                      </div>
                    </div>

                    <div className="flex items-center gap-3">
                      <span
                        className={`rounded-full px-2 py-0.5 text-[10px] font-medium border ${
                          item.status === 'READY'
                            ? 'border-emerald-800/80 bg-emerald-950/40 text-emerald-400'
                            : item.status === 'UPLOADING'
                            ? 'border-indigo-800/80 bg-indigo-950/40 text-indigo-400'
                            : item.status === 'REASSEMBLING'
                            ? 'border-cyan-800/80 bg-cyan-950/40 text-cyan-400'
                            : 'border-red-800/80 bg-red-950/40 text-red-400'
                        }`}
                      >
                        {item.status}
                      </span>

                      {item.status === 'READY' && (
                        <button
                          onClick={() => setActivePreview(item)}
                          className="flex items-center gap-1 rounded-md border border-zinc-800 bg-zinc-900 px-2.5 py-1 text-[11px] text-zinc-300 hover:bg-zinc-800 transition"
                        >
                          <Play className="h-3 w-3" />
                          <span>Stream</span>
                        </button>
                      )}

                      <button
                        onClick={() => handleDeleteMedia(item.id)}
                        title="Delete Media"
                        className="rounded-md p-1.5 text-zinc-500 hover:text-red-400 hover:bg-red-950/30 transition"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </section>
      </main>
    </div>
  );
};
