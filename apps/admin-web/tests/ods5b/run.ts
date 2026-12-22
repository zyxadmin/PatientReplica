// Run from admin-web only after the isolated Docker preflight and authorization.
// No existing network, service, host port, volume or bind mount is used.
import { execFileSync } from 'node:child_process'
import { createHash, randomUUID } from 'node:crypto'
import { readFileSync, mkdirSync, writeFileSync } from 'node:fs'
import { strict as assert } from 'node:assert'
import { join } from 'node:path'

const name = process.env.ODS5B_RUN ?? ''
assert.match(name, /^[A-Za-z0-9_-]+$/)
const dir = join('.cache/ods5b', name)
mkdirSync(dir)
const group = 'pr-ods5b-' + randomUUID()
const python =
  'python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64'
const workbook =
  '../../../work-artifacts/PatientReplica/active/ods-raw-data/evidence/T9/sample.xlsx'
const flags = ['RETRY_FAILED_ROWS', 'RESCAN', 'VOID_FILE', 'VOID_BATCH']
const digest = (file: string) => createHash('sha256').update(readFileSync(file)).digest('hex')
assert.equal(
  digest('Dockerfile.dockerignore'),
  'c60f255812eb425e47b2530f4df8c167385579803284ac64774387bb4fe97fe7',
)
assert.equal(
  digest('../../packages/contracts/admin-api/openapi.json'),
  '8ad5798d0628fe92c2a31260ffc5501fd804301a79cba1bd8b12c7c2cc1c0a7d',
)
assert.equal(digest(workbook), '2c8500120d6ce735560434c492e1bb3ba211f32adc7f008b5cc3b29e9c758b0d')
const cleanup: string[][] = []
function docker(args: string[], stream = false) {
  return execFileSync('docker', ['--context', 'desktop-linux', ...args], {
    encoding: 'utf8',
    stdio: stream ? 'inherit' : ['ignore', 'pipe', 'inherit'],
  })?.trim()
}
function check(label: string, callback: () => void) {
  try {
    callback()
    console.log('PASS', label)
  } catch (error) {
    console.error('FAIL', label, error)
    process.exitCode = 1
  }
}
function container(...args: string[]) {
  const id = docker(args)
  assert.match(id, /^[a-f0-9]{64}$/)
  cleanup.unshift(['rm', '-f', id])
  console.log('container', id)
  return id
}
function build(variant: string, enabled: string[]) {
  const image = group + ':' + variant
  console.log('build', image, enabled)
  const params = enabled.flatMap((key) => ['--build-arg', 'VITE_ODS_' + key + '=true'])
  docker(
    [
      'build',
      '--pull=false',
      '--progress=plain',
      '-f',
      'Dockerfile',
      '-t',
      image,
      ...params,
      '../..',
    ],
    true,
  )
  cleanup.push(['image', 'rm', '--no-prune', image])
  const [info] = JSON.parse(docker(['image', 'inspect', image]))
  console.log(variant, info.Id)
  assert.equal(info.Config.User, 'nginx')
  assert.doesNotMatch(info.Config.Env.join('\n'), /VITE_ODS_/)
  const id = container('create', '--pull=never', '--network', 'none', image)
  const site = join(dir, variant)
  mkdirSync(site)
  docker(['cp', id + ':/site/.', site])
  const config = site + '.conf'
  docker(['cp', id + ':/etc/nginx/nginx.conf', config])
  assert.equal(digest(config), digest('nginx.conf'))
  console.log(variant, 'index', digest(join(site, 'index.html')))
  return image
}
function proxy(image: string) {
  const network = docker(['network', 'create', '--internal', group])
  assert.match(network, /^[a-f0-9]{64}$/)
  cleanup.unshift(['network', 'rm', network])
  assert.equal(docker(['network', 'inspect', '-f', '{{.Internal}}', network]), 'true')
  const run = ['run', '--pull=never', '-d', '--network', group, '--network-alias']
  const stub = container(
    ...run,
    'mysql',
    '--user',
    '65534:65534',
    python,
    'python',
    '-B',
    '-c',
    'import time;time.sleep(600)',
  )
  docker(['cp', 'tests/ods5b/wire.py', stub + ':/tmp/wire.py'])
  docker(['cp', workbook, stub + ':/tmp/sample.xlsx'])
  const web = container(...run, 'web', image)
  const config = docker(['exec', web, 'nginx', '-T'])
  writeFileSync(join(dir, 'nginx.txt'), config)
  // This image has one server and only the stock MIME include. Require common
  // settings once, outside locations, so a per-route override cannot hide a regression.
  const main = config
    .split('# configuration file /etc/nginx/mime.types:')[0]!
    .replace(/#.*/g, '')
    .replace(/\s+/g, ' ')
  check('shared proxy policy', () => {
    assert.deepEqual(main.match(/\binclude [^;]+;/g), ['include /etc/nginx/mime.types;'])
    const blocks = main.split(/\bserver \{/)
    assert.equal(blocks.length, 2)
    assert.deepEqual(main.match(/\bclient_body_temp_path [^;]+;/g), [
      'client_body_temp_path /tmp/body;',
    ])
    assert.match(blocks[0]!, /\bhttp \{[^{}]*\bclient_body_temp_path \/tmp\/body;/)
    const server = blocks[1]!.split(/\blocation /)[0]!.replace(/\{[^{}]*\}/g, '')
    assert.deepEqual(main.match(/\bproxy_buffering [^;]+;/g), ['proxy_buffering off;'])
    assert.match(server, /\bproxy_buffering off;/)
    assert.match(main, /\blocation \/api\/ \{[^{}]*\bproxy_pass http:\/\/mysql:8000;/)
  })
  check('effective upload policy', () => {
    const location = main.match(/location\s+=\s+\/api\/v1\/ods\/import-batches\s*\{([^{}]+)\}/)?.[1]
    assert.ok(location, 'missing exact upload location')
    for (const rule of [
      'proxy_request_buffering on',
      'client_body_timeout 120s',
      'proxy_connect_timeout 5s',
      'proxy_send_timeout 120s',
      'proxy_read_timeout 120s',
      'proxy_next_upstream off',
    ]) {
      assert.ok(location.includes(rule + ';'), rule)
    }
  })
  check('live proxy', () => docker(['exec', stub, 'python', '-B', '-u', '/tmp/wire.py'], true))
  assert.equal(docker(['exec', web, 'find', '/tmp/body', '-type', 'f']), '')
}
console.log(group, 'Dockerfile', digest('Dockerfile'), 'nginx.conf', digest('nginx.conf'))
try {
  const image = build('default', [])
  for (const key of flags) build(key.toLowerCase(), [key])
  build('all', flags)
  check('build parameters', () => {
    const file = readFileSync('Dockerfile', 'utf8')
    assert.doesNotMatch(file, /VITE_ODS_MOCK/)
    const stage = file.split(/^FROM /m)[1]!.split('RUN pnpm api:generate')[0]!
    for (const key of flags)
      assert.ok(stage.split(/\r?\n/).includes('ARG VITE_ODS_' + key + '=false'), key)
  })
  check('network and temporary files', () => proxy(image))
} finally {
  for (const args of cleanup) check('cleanup ' + args.at(-1), () => docker(args))
}
