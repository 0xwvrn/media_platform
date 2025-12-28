import React from 'react';

export const HomePage: React.FC = () => {
  return (
    <div className="min-h-screen bg-zinc-950 text-zinc-100">

      <main className="mx-auto max-w-4xl px-6 py-12">
        <div className="rounded-2xl border border-zinc-800/80 bg-zinc-900/30 p-12 text-center backdrop-blur">
          <div className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-xl border border-zinc-800 bg-zinc-900 text-zinc-500">
            {"[>]"}
          </div>
          <h2 className="text-lg font-semibold text-zinc-200">Media Pipeline Engine</h2>
          <p className="mt-1 text-sm text-zinc-500">
            Upload, processing, and chunked retrieval modules will be mounted here next.
          </p>
        </div>
      </main>
    </div>
  );
};