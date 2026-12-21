/**
 * The running code's version (contract §7 · W14 release manifest): GET /api/meta versions.system_version and sut_hash
 * — the same SUT hash as presentation/build_deck.py sut_hash (safeslot/**\/*.py outside eval/ and api/). Shown in the
 * expert sidebar (the source badge, main.js) and on the overview / evaluation next to the code version the results
 * files were made with (their meta.system_version) — the two can differ while the system under test is the same, so
 * the page names both and never claims more than the data says.
 *
 *   codeVersion(meta)                      → { server, sut } (null when unknown — an older server)
 *   versionChips({ meta, results, live })  → [chip…] for a row; none offline (live false: a recording's meta names
 *                                            the code it was recorded with, not a server running now) or when the
 *                                            server's version is unknown
 */
import { h } from './dom.js';
import { icon } from './icons.js';
import { t, register } from '../i18n.js';

register('ver', {
  ko: {
    server: '지금 서버 코드', sut: 'SUT 해시', results: '결과 파일 코드',
    server_tip: '이 서버가 지금 실행하는 코드의 버전 (GET /api/meta versions.system_version)',
    sut_tip: '시험 대상 코드(SUT)의 해시 — safeslot/ 아래에서 eval/·api/를 뺀 파일 전체 (PREREGISTRATION.md의 정의) · {hash}',
    same: '결과와 같은 코드', same_tip: '결과 파일을 만든 코드 버전과 지금 서버의 코드 버전이 같아요',
    differs: '결과는 다른 코드 버전', differs_tip: '결과 파일({res})은 지금 서버({srv})와 다른 코드 버전으로 만들었어요 — 시험 대상(SUT)이 같은지는 PREREGISTRATION.md의 재실행 기록에서 확인할 수 있어요',
  },
  ru: {
    server: 'Код сервера', sut: 'Хеш SUT', results: 'Код файлов результатов',
    server_tip: 'Версия кода, который сейчас выполняет этот сервер (GET /api/meta versions.system_version)',
    sut_tip: 'Хеш тестируемого кода (SUT) — все файлы safeslot/ кроме eval/ и api/ (определение из PREREGISTRATION.md) · {hash}',
    same: 'тот же код, что у результатов', same_tip: 'Файлы результатов сделаны той же версией кода, что работает на сервере',
    differs: 'результаты — другая версия кода', differs_tip: 'Файлы результатов ({res}) сделаны другой версией кода, чем сервер ({srv}); совпадает ли SUT — видно в записях перезапусков в PREREGISTRATION.md',
  },
});

const HEX = /^[0-9a-f]{12,}$/i;

/** The server's code version and SUT hash from /api/meta (sut_hash at the top or in versions; null when absent). */
export function codeVersion(meta) {
  const versions = meta && meta.versions && typeof meta.versions === 'object' ? meta.versions : {};
  const v = typeof versions.system_version === 'string' ? versions.system_version : null;
  const raw = meta && typeof meta.sut_hash === 'string' ? meta.sut_hash : typeof versions.sut_hash === 'string' ? versions.sut_hash : null;
  return { server: v, sut: raw && HEX.test(raw) ? raw : null };
}

/** 'ss-ed8e99294059' → 'ss-ed8e99' (the badge); other strings unchanged. */
export const shortVersion = (v) => (/^ss-[0-9a-f]{7,}$/i.test(String(v || '')) ? String(v).slice(0, 9) : String(v || ''));

/**
 * Chips for one row: the server's code version, its SUT hash, and — given a results file's meta — the code version
 * that made the results with "same" / "other version" said plainly. [] when the server's version is unknown.
 */
export function versionChips({ meta, results = null, live = true } = {}) {
  const { server, sut } = live ? codeVersion(meta) : { server: null, sut: null };
  if (!server) return [];
  const out = [h('code', { class: 'kv ver-chip', 'data-tip': t('ver.server_tip') }, icon('server'), `${t('ver.server')} `, h('b', null, server))];
  if (sut) out.push(h('code', { class: 'kv ver-chip', 'data-tip': t('ver.sut_tip', { hash: sut }) }, icon('hash'), `${t('ver.sut')} `, h('b', null, `${sut.slice(0, 12)}…`)));
  const res = results && typeof results.system_version === 'string' ? results.system_version : null;
  if (res) {
    const same = res === server;
    const tip = same ? t('ver.same_tip') : t('ver.differs_tip', { res, srv: server });
    out.push(h('code', { class: 'kv ver-chip', 'data-tip': tip }, icon('doc'), `${t('ver.results')} `, h('b', null, res)),
      h('span', { class: `kv ver-chip ver-cmp${same ? ' okv' : ''}`, 'data-tip': tip }, icon(same ? 'check' : 'info'), same ? t('ver.same') : t('ver.differs')));
  }
  return out;
}
