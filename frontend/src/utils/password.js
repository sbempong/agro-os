// Mirrors NewPassword in backend/app/schemas/auth.py. For setting a password, never for login.
const MIN_LENGTH = 8
const MAX_BYTES = 72 // bcrypt ignores anything longer

export const PASSWORD_HINT = `At least ${MIN_LENGTH} characters.`

/** Why a new password is not acceptable, or null when it is. */
export function passwordProblem(password) {
  if ([...password].length < MIN_LENGTH) return `Password must be at least ${MIN_LENGTH} characters long.`
  if (new window.TextEncoder().encode(password).length > MAX_BYTES) {
    return `Password must be at most ${MAX_BYTES} bytes long (accented letters and emoji count as more than one).`
  }
  return null
}
