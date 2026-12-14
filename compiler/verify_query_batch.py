"""Batch read-only VM queries whose protocol requires an empty stderr stream."""


def vm_queries(recorder, compiler, manifest, standalone, queries, *, kind='gate_failure', expected=0):
    """Observe immutable inputs using one checked program, without retrying.

    Each query is its complete argument list. Keep fuel and heap controls on
    the individual case; native execution remains the caller's responsibility.
    A valid stdout result must never hide diagnostics on the separated stream.
    Group diagnostic queries by their exact expected exit code; never accept
    arbitrary exits just because their stdout looks valid.
    """
    start = len(recorder.commands)
    outputs = recorder.run_batch(compiler, manifest, [
        (args, {'separate_stderr': True, 'kind': kind, 'expected': expected}) for args in queries
    ], cwd=standalone)
    records = [r for r in recorder.commands[start:] if not r.get('batch_transport')]
    if len(outputs) != len(queries) or len(records) != len(queries):
        raise ValueError('missing VM query observation')
    for record in records:
        stderr = recorder.directory / record['stderr_log']
        if stderr.read_bytes():
            raise ValueError('unexpected VM query stderr: ' + str(stderr))
    return outputs
