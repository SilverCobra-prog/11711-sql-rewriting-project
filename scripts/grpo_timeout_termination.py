"""Stop timed-out trajectories inside the pinned TRL 1.18.2 tool loop.

TRL's environment API has no terminal-state hook. Preserve its loop and masking,
but exclude timed-out environments using its existing per-sample exit path.
The original failing tool call remains in the completion and receives -2.
"""
import inspect
import textwrap
import types


def install_timeout_termination(trainer_class):
    original = trainer_class._tool_call_loop
    if getattr(original, '_timeout_termination', False):
        return
    source = textwrap.dedent(inspect.getsource(original))
    tool_anchor = 'for tool_call in tool_call_list:\n'
    exit_anchor = 'len(pct) >= max_model_len'
    if source.count(tool_anchor) != 1 or source.count(exit_anchor) != 1:
        raise RuntimeError('Unsupported TRL tool loop: timeout termination patch must be reviewed')
    source = source.replace(tool_anchor, tool_anchor +
        '                if self.environments and getattr(self.environments[idx_with_tool], "_verification_timed_out", False):\n'
        '                    break\n')
    source = source.replace(exit_anchor, exit_anchor +
        ' or (self.environments and getattr(self.environments[i], "_verification_timed_out", False))')
    namespace = {}
    # Compile in class scope to preserve the __class__ cell used by zero-arg super.
    exec(compile('class _Patched:\n' + textwrap.indent(source, '    '),
                 inspect.getfile(original), 'exec'), namespace)
    replacement = namespace['_Patched']._tool_call_loop
    if replacement.__code__.co_freevars != original.__code__.co_freevars:
        raise RuntimeError('TRL tool-loop closure differs; refusing unsafe patch')
    patched = types.FunctionType(replacement.__code__, original.__globals__,
                                 original.__name__, original.__defaults__, original.__closure__)
    patched.__kwdefaults__ = original.__kwdefaults__
    patched._timeout_termination = True
    trainer_class._tool_call_loop = patched
