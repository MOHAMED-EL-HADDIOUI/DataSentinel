import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, relative, resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

const ROOT = process.cwd();

function walk(dir: string): string[] {
  const out: string[] = [];
  for (const entry of readdirSync(dir)) {
    if (['node_modules', '.next', 'test-results', 'playwright-report'].includes(entry)) continue;
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) out.push(...walk(full));
    else if (/\.(ts|tsx)$/.test(entry)) out.push(full);
  }
  return out;
}

const SOURCE_DIRS = ['app', 'components', 'features', 'lib'];
const sourceFiles = SOURCE_DIRS.flatMap((dir) => {
  try {
    return walk(resolve(ROOT, dir));
  } catch {
    return [];
  }
});

function importsOf(source: string): string[] {
  return [...source.matchAll(/(?:from\s+|import\s*\()["']([^"']+)["']/g)]
    .map((m) => m[1])
    .filter((value): value is string => typeof value === 'string');
}

describe('frontend five-layer architecture', () => {
  it('does not depend on database clients or server-side persistence packages', () => {
    const pkg = JSON.parse(readFileSync(resolve(ROOT, 'package.json'), 'utf8')) as {
      dependencies?: Record<string, string>;
      devDependencies?: Record<string, string>;
    };
    const deps = Object.keys({ ...(pkg.dependencies ?? {}), ...(pkg.devDependencies ?? {}) });
    const forbidden = [
      'pg',
      'postgres',
      'mysql',
      'mysql2',
      'mongodb',
      'mongoose',
      'redis',
      'ioredis',
      'sqlite3',
      'better-sqlite3',
      'prisma',
      '@prisma/client',
      'drizzle-orm',
      'typeorm',
      'sequelize',
      'knex',
    ];
    expect(deps.filter((dep) => forbidden.includes(dep))).toEqual([]);
  });

  it('keeps server-only modules and process.env out of client components', () => {
    const violations: string[] = [];
    for (const file of sourceFiles) {
      const source = readFileSync(file, 'utf8');
      const isClient =
        source.slice(0, 400).includes("'use client'") ||
        source.slice(0, 400).includes('"use client"');
      for (const imported of importsOf(source)) {
        if (
          imported.startsWith('datasentinel_') ||
          ['pg', 'postgres', 'mysql', 'mongodb', 'redis', 'sqlite3'].includes(imported)
        ) {
          violations.push(`${relative(ROOT, file)} imports forbidden module ${imported}`);
        }
        if (
          isClient &&
          (imported.startsWith('@/lib/api/server') ||
            ['next/headers', 'next/server', 'server-only', 'fs', 'path', 'child_process'].includes(
              imported,
            ))
        ) {
          violations.push(`${relative(ROOT, file)} client imports server-only module ${imported}`);
        }
      }
      if (isClient) {
        if (source.includes('process.env'))
          violations.push(`${relative(ROOT, file)} reads process.env in client code`);
        if (/\bfetch\s*\(/.test(source))
          violations.push(`${relative(ROOT, file)} uses direct fetch in client code`);
      }
    }
    expect(violations).toEqual([]);
  });

  it('uses the generated API client for browser requests', () => {
    const clientFiles = sourceFiles.filter(
      (file) =>
        file.includes(`${join('features', '')}`) || file.includes(`${join('components', '')}`),
    );
    for (const file of clientFiles) {
      const source = readFileSync(file, 'utf8');
      if (/\bfetch\s*\(/.test(source)) {
        throw new Error(`${relative(ROOT, file)} bypasses the approved API client with fetch()`);
      }
    }
    const serverHelper = readFileSync(resolve(ROOT, 'lib/api/server.ts'), 'utf8');
    expect(serverHelper).toContain("import 'server-only';");
  });
});
