"""Start an owned local server process for demos and tests, then clean it up."""
from contextlib import contextmanager
from pathlib import Path
import select
import subprocess
import tempfile


@contextmanager
def local_server(executable, aof=None, *, allow_sigkill=False, extra_args=(), env=None,
                 startup_timeout=15):
    command = [str(Path(executable).resolve()), '--port', '0']
    if aof:
        path = Path(aof).resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        command += ['--aof', str(path)]
    command.extend(extra_args)
    with tempfile.TemporaryFile(mode='w+b') as errors:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=errors, env=env)
        try:
            ready, _, _ = select.select([process.stdout], [], [], startup_timeout)
            if not ready:
                raise TimeoutError(f'Server did not finish startup within {startup_timeout} seconds')
            line = process.stdout.readline().decode()
            if not line.startswith('Listening on 127.0.0.1:'):
                errors.seek(0)
                raise RuntimeError('Server startup failed: ' + errors.read().decode())
            yield int(line.strip().rsplit(':', 1)[1]), process
        finally:
            if process.poll() is None:
                process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                raise RuntimeError('server did not stop cleanly')
            process.stdout.close()
            errors.seek(0)
            diagnostics = errors.read().decode()
            allowed = (0, -9) if allow_sigkill else (0,)
            if process.returncode not in allowed or 'Sanitizer' in diagnostics or 'runtime error:' in diagnostics:
                raise RuntimeError(f'Server exited {process.returncode}: {diagnostics}')
