"""Private native config files, scoped to an authenticated Ocean user."""
import hashlib
import json
import os
import tempfile
import tomllib
from pathlib import Path
from uuid import UUID

from .core import Problem

MAX_CONFIG = 65536
FILES = {'codex': 'config.toml', 'claude': 'settings.json', 'opencode': 'opencode.json'}
TEMPLATES = {'codex': '# Настройки Codex\n', 'claude': '{}\n', 'opencode': '{}\n'}


def validate(agent, content):
    if agent not in FILES:
        raise Problem('NotFound', 404)
    try:
        if not isinstance(content, str) or '\x00' in content or len(content.encode('utf-8')) > MAX_CONFIG:
            raise ValueError()
        def invalid_constant(_):
            raise ValueError()
        value = tomllib.loads(content) if agent == 'codex' else json.loads(content, parse_constant=invalid_constant)
        if not isinstance(value, dict):
            raise ValueError()
        # JSON's NaN/Infinity are not valid native configuration values.
        if agent != 'codex':
            json.dumps(value, allow_nan=False)
    except (ValueError, TypeError, UnicodeError):
        raise Problem('InvalidAgentConfig', 422) from None


def location(settings, owner, agent):
    if agent not in FILES:
        raise Problem('NotFound', 404)
    if settings.agent_config_dir is None:
        return None
    return Path(settings.agent_config_dir) / str(UUID(str(owner))) / agent / FILES[agent]


def read(settings, owner, agent):
    path = location(settings, owner, agent)
    try:
        content = path.read_text(encoding='utf-8') if path else None
    except FileNotFoundError:
        content = None
    if content is not None:
        validate(agent, content)
    return {'agent_type': agent, 'filename': FILES[agent], 'configured': content is not None,
            'revision': hashlib.sha256(content.encode()).hexdigest() if content is not None else None,
            'content': content if content is not None else TEMPLATES[agent]}


def lock(db, owner, agent):
    db.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))', (f'agent-settings/{owner}/{agent}',))


def claude_account(db, settings, owner):
    """A completed native OAuth login selects subscription auth for future sessions."""
    with db.transaction():
        lock(db,owner,'claude')
        previous=read(settings,owner,'claude')
        config=json.loads(previous['content'])
        env=config.get('env',{})
        if isinstance(env,dict):
            for key in list(env):
                if key.startswith('ANTHROPIC_') or key.startswith('CLAUDE_CODE_USE_'):
                    env.pop(key)
        config.pop('model',None)
        if config!=json.loads(previous['content']):
            save(db,settings,owner,'claude',json.dumps(config,ensure_ascii=False,indent=2)+'\n',previous['revision'])


def opencode_account(db, settings, owner, model):
    if not isinstance(model,str) or not model.startswith('openai/') or len(model)>512 or any(ord(c)<32 for c in model):
        return
    with db.transaction():
        lock(db,owner,'opencode')
        previous=read(settings,owner,'opencode')
        config=json.loads(previous['content'])
        config['model']=model
        providers=config.get('provider',{})
        provider=providers.get('openai',{}) if isinstance(providers,dict) else {}
        options=provider.get('options',{}) if isinstance(provider,dict) else {}
        if isinstance(options,dict):
            options.pop('apiKey',None)
            options.pop('baseURL',None)
        save(db,settings,owner,'opencode',json.dumps(config,ensure_ascii=False,indent=2)+'\n',previous['revision'])


def save(db, settings, owner, agent, content, expected_revision):
    validate(agent, content)
    path = location(settings, owner, agent)
    if path is None:
        raise Problem('AgentSettingsUnavailable', 503)
    with db.transaction():
        lock(db, owner, agent)
        previous = read(settings, owner, agent)
        if previous['revision'] != expected_revision:
            if previous['configured'] and previous['content'] == content:
                return previous  # Safe repeat of a completed PUT after a lost response.
            raise Problem('RevisionConflict', 409)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # UUID owner directory is also private, including when it was created as a parent.
        path.parent.parent.chmod(0o700)
        fd, temporary = tempfile.mkstemp(prefix='.config-', dir=path.parent)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            Path(temporary).unlink(missing_ok=True)
        return read(settings, owner, agent)
