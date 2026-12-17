import { describe, expect, it, vi } from 'vitest';
import {
  callTool,
  objectOf,
  register,
  toZod,
} from '../config/omp/extensions/lunaschal.js';

function json(body, status = 200) {
  return {
    ok: status < 400,
    status,
    json: async () => body,
    text: async () => JSON.stringify(body),
  };
}

// A recording stand-in for omp's Zod-compatible builder: each node says what
// it is, and the chained calls are kept on it.
function node(kind, extra = {}) {
  const make = props => ({
    ...props,
    describe: d => make({ ...props, description: d }),
    optional: () => make({ ...props, isOptional: true }),
    min: v => make({ ...props, minItems: v }),
    max: v => make({ ...props, maxItems: v }),
  });
  return make({ kind, ...extra });
}
const z = {
  string: () => node('string'),
  number: () => node('number'),
  boolean: () => node('boolean'),
  any: () => node('any'),
  enum: values => node('enum', { values }),
  array: item => node('array', { item }),
  object: shape => node('object', { shape }),
};

const SEARCH = {
  name: 'library_search',
  description: 'Search the library',
  parameters: {
    type: 'object',
    properties: {
      queries: {
        type: 'array',
        items: { type: 'string' },
        minItems: 1,
        maxItems: 4,
      },
    },
    required: ['queries'],
  },
};
const WEB = {
  name: 'web_research',
  description: 'Research the web',
  parameters: {
    type: 'object',
    properties: {
      question: { type: 'string' },
      current: { type: 'boolean', description: 'About now.' },
    },
    required: ['question'],
  },
};

describe('toZod', () => {
  it('converts the shapes the host offers, with bounds and descriptions', () => {
    const schema = objectOf(SEARCH.parameters, z);
    expect(schema.kind).toBe('object');
    const queries = schema.shape.queries;
    expect(queries).toMatchObject({ kind: 'array', minItems: 1, maxItems: 4 });
    expect(queries.isOptional).toBeUndefined();
    expect(queries.item.kind).toBe('string');
  });

  it('makes only the non-required properties optional', () => {
    const { shape } = objectOf(WEB.parameters, z);
    expect(shape.question.isOptional).toBeUndefined();
    expect(shape.current).toMatchObject({
      kind: 'boolean',
      isOptional: true,
      description: 'About now.',
    });
  });

  it('lets an unknown shape through rather than refusing the tool', () => {
    expect(toZod({ type: 'weird' }, z).kind).toBe('any');
    expect(toZod({ type: 'string', enum: ['a', 'b'] }, z)).toMatchObject({
      kind: 'enum',
      values: ['a', 'b'],
    });
  });
});

describe('register', () => {
  it('registers what the host lists as top-level, read-only tools', async () => {
    const pi = { registerTool: vi.fn(), zod: z };
    await register(pi, async () => json({ tools: [SEARCH, WEB] }));
    const tools = pi.registerTool.mock.calls.map(c => c[0]);
    expect(tools.map(t => t.name)).toEqual(['library_search', 'web_research']);
    for (const t of tools) {
      expect(t.loadMode).toBe('essential');
      expect(t.approval).toBe('read');
      expect(t.parameters.kind).toBe('object');
    }
    expect(tools[1].description).toBe('Research the web');
  });

  it('registers nothing when the host cannot be reached', async () => {
    const pi = { registerTool: vi.fn(), zod: z };
    await register(pi, async () => {
      throw new Error('ECONNREFUSED');
    });
    expect(pi.registerTool).not.toHaveBeenCalled();
  });

  it('forwards a call to the host and returns its text', async () => {
    const pi = { registerTool: vi.fn(), zod: z };
    const fetchImpl = vi.fn(async (url, init) =>
      init ? json({ text: 'found it' }) : json({ tools: [WEB] })
    );
    await register(pi, fetchImpl);
    const [tool] = pi.registerTool.mock.calls[0];
    const out = await tool.execute('id', { question: 'what is new?' });
    expect(out.content[0].text).toBe('found it');
    const [url, init] = fetchImpl.mock.calls[1];
    expect(url).toBe('http://127.0.0.1:8080/lunaschal/tools/web_research');
    expect(JSON.parse(init.body)).toEqual({ question: 'what is new?' });
  });
});

describe('callTool', () => {
  it('turns a failure into text the model can read', async () => {
    const out = await callTool('web_research', {}, undefined, async () => {
      throw new Error('socket closed');
    });
    expect(out.content[0].text).toContain('web_research failed: socket closed');
  });
});
