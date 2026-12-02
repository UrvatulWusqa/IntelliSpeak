// Password strength rules (FR15.17). Mirror these in Supabase:
// Authentication > Providers > Email > Minimum password length = 8 and
// Password requirements = "Lowercase, uppercase letters and digits".
export const PASSWORD_RULES = [
  { id: 'length', label: 'At least 8 characters', test: (p) => p.length >= 8 },
  { id: 'lower', label: 'A lowercase letter', test: (p) => /[a-z]/.test(p) },
  { id: 'upper', label: 'An uppercase letter', test: (p) => /[A-Z]/.test(p) },
  { id: 'digit', label: 'A number', test: (p) => /\d/.test(p) },
];

export const MAX_PASSWORD = 72; // bcrypt limit used by Supabase

export function checkPassword(password = '') {
  const results = PASSWORD_RULES.map((r) => ({ ...r, ok: r.test(password) }));
  return { results, valid: results.every((r) => r.ok) && password.length <= MAX_PASSWORD };
}

export function passwordError(password) {
  if (!password) return 'Password is required.';
  if (password.length > MAX_PASSWORD) return `Use at most ${MAX_PASSWORD} characters.`;
  return checkPassword(password).valid ? '' : 'Password does not meet all the requirements below.';
}
