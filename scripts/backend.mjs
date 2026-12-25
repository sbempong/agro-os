// Runs the backend npm scripts with the repository's .venv on any platform.
// Usage: node scripts/backend.mjs <command> [extra arguments]
import { spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = join(dirname(fileURLToPath(import.meta.url)), '..')
const backend = join(root, 'backend')
const windows = process.platform === 'win32'
const venv = join(root, '.venv')
const venvPython = windows ? join(venv, 'Scripts', 'python.exe') : join(venv, 'bin', 'python')

const commands = {
  api: { args: ['-m', 'uvicorn', 'main:app', '--reload'], cwd: backend },
  test: { args: ['-m', 'pytest', 'backend/tests'] },
  'train-ai': { args: ['-m', 'app.agro_ai.train'] },
  'purge-demo': { args: ['backend/scripts/purge_demo_data.py'] },
}

// Ctrl+C reaches the child directly; wait for it to shut down.
process.on('SIGINT', () => {})

/** Resolves to the exit code, or null when the program does not exist. */
function run(program, args, cwd = root) {
  return new Promise((resolve, reject) => {
    const child = spawn(program, args, { cwd, stdio: 'inherit', env: { ...process.env, PYTHONPATH: backend } })
    child.on('error', error => (error.code === 'ENOENT' ? resolve(null) : reject(error)))
    child.on('exit', code => resolve(code ?? 1))
  })
}

async function setup() {
  const interpreters = windows ? [['py', '-3'], ['python']] : [['python3'], ['python']]
  let code = null
  for (const [program, ...flags] of interpreters) {
    code = await run(program, [...flags, '-m', 'venv', venv])
    if (code !== null) break
  }
  if (code === null) console.error('Python 3 was not found. Install it and try again.')
  if (code !== 0) return code ?? 1
  return run(venvPython, ['-m', 'pip', 'install', '-r', join(backend, 'requirements.txt')])
}

async function main([name, ...extra]) {
  if (name === 'setup') return setup()
  const command = Object.hasOwn(commands, name ?? '') ? commands[name] : null
  if (!command) {
    console.error(`Usage: node scripts/backend.mjs <${['setup', ...Object.keys(commands)].join('|')}> [arguments]`)
    return 2
  }
  if (!existsSync(venvPython)) {
    console.error('The backend virtual environment is missing. Run: npm run setup:backend')
    return 1
  }
  return run(venvPython, [...command.args, ...extra], command.cwd)
}

process.exitCode = await main(process.argv.slice(2))
