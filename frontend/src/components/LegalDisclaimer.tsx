export function LegalDisclaimer() {
  return (
    <aside
      role="note"
      aria-label="Legal disclaimer"
      className="rounded-lg border border-amber-300 bg-amber-50 p-4 text-sm text-amber-900"
    >
      <p className="font-semibold">Informational tool — not a legal land record</p>
      <p className="mt-1">
        A GPS match does not establish legal ownership or certified land boundaries. GPS
        accuracy, map georeferencing accuracy and plot digitization accuracy are separate and
        each has limits. Always verify with official revenue records.
      </p>
    </aside>
  );
}
