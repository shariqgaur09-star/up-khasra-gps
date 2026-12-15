import { useEffect, useRef } from 'react';

import { BOOKMARKLET } from '../../lib/bhunaksha';

export function BhunakshaPage() {
  const link = useRef<HTMLAnchorElement>(null);
  // React refuses javascript: URLs in JSX, so the bookmarklet href is set directly.
  useEffect(() => {
    link.current?.setAttribute('href', BOOKMARKLET);
  }, []);
  return (
    <div className="space-y-4">
      <h1 className="text-2xl font-bold">Import a village from Bhu-Naksha</h1>
      <ol className="list-decimal space-y-2 pl-6">
        <li>
          Drag this button to your browser&apos;s bookmarks bar (once):{' '}
          <a
            ref={link}
            onClick={(e) => { e.preventDefault(); }}
            className="inline-block cursor-move rounded bg-green-800 px-3 py-1 font-semibold text-white"
          >
            Khasra export
          </a>
        </li>
        <li>
          In the admin: <strong>Villages → the village → Automatic import from Bhu-Naksha</strong>, enter the 14-digit
          Bhu-Naksha village code and press <strong>Start import</strong>. Copy the one-time code.
        </li>
        <li>
          Open <a href="https://upbhunaksha.gov.in" target="_blank" rel="noreferrer" className="underline">upbhunaksha.gov.in</a>,
          click <strong>Khasra export</strong> in the bookmarks bar → <strong>Sync with Khasra GPS…</strong> and paste the code.
        </li>
        <li>
          Keep the tab open. The app downloads the village map, georeferences it, traces every plot, numbers each one
          with Bhu-Naksha&apos;s own answer, recovers plots the trace missed from close-ups, checks random GPS points
          against Bhu-Naksha and shows a coverage report.
        </li>
        <li>A reviewer verifies the plots, then validate and publish.</li>
      </ol>
      <p className="text-sm text-slate-600">
        The export uses the map images Bhu-Naksha shows you in your own browser session. Make sure your use of
        this data is permitted. Automatic results are drafts that must be checked against the map.
      </p>
    </div>
  );
}
