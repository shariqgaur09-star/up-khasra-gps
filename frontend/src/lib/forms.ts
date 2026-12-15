/** Trimmed text value of a form field ('' for missing fields or files). */
export function formText(form: FormData, key: string): string {
  const value = form.get(key);
  return typeof value === 'string' ? value.trim() : '';
}

/** Exact value (no trimming), e.g. for passwords. */
export function formRaw(form: FormData, key: string): string {
  const value = form.get(key);
  return typeof value === 'string' ? value : '';
}
