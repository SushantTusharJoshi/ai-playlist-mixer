'use client';
import { use, useEffect, useState, useCallback, useRef } from 'react';
import { api } from '../../../lib/api';
import { loadUtm, rememberUtm } from '../../../lib/utm';
import { GAVE_UP_MESSAGE, RETRYING_MESSAGE, hasStoredSeat, leaveParty, loadUserKey, restoreGuest, restoreWithRetry, saveUserKey, type Guest } from '../../../lib/guest-session';
import { joinErrorMessage, rateErrorMessage, voteErrorMessage } from '../../../lib/errors';
import Player from '@/app/components/Player';
import { PlayIcon } from '@/app/components/Icons';
import type { NowPlaying } from '@/lib/player-state';
import { MAX_GUESTS, POLL_INTERVAL_MS } from '@/lib/room';
import { energyLabel, energyText, energyTransitions } from '@/lib/energy';
import { RATING_VALUES, RATING_WORDS } from '@/lib/rating';

export default function PartyPage({ params }: { params: Promise<{ code: string }> }) {
  const { code } = use(params);
  const [genres, setGenres] = useState<string[]>([]);
  const [members, setMembers] = useState<any[]>([]);
  const [queue, setQueue] = useState<any[]>([]);
  const [summary, setSummary] = useState('');
  // Guests see the room's player read-only; <Player> merges now playing by seq.
  const [incomingNp, setIncomingNp] = useState<any>(null);
  const [npId, setNpId] = useState('');
  const [upNextId, setUpNextId] = useState<string | null>(null);
  const onNowPlaying = useCallback((np: NowPlaying) => setNpId(np.track_id), []);
  const [userId, setUserId] = useState('');
  const [userKey, setUserKey] = useState('');
  const [userName, setUserName] = useState('');
  const [selGenre, setSelGenre] = useState('');
  const [joining, setJoining] = useState(false);
  const [joinMsg, setJoinMsg] = useState('');
  // 'unknown' until the page has mounted (storage is not readable before), 'checking' only when a seat key
  // is stored, then 'done'. A returning guest never sees the join form first; a first-time visitor never
  // sees "Rejoining the party...".
  const [restoring, setRestoring] = useState<'unknown' | 'checking' | 'done'>('unknown');
  const [restoreMsg, setRestoreMsg] = useState('');
  const [voted, setVoted] = useState<Record<string, number>>({});
  const [voteMsg, setVoteMsg] = useState('');
  // Leave asks on the page itself (no native dialog): 'idle', then 'confirm', then 'leaving'.
  const [leaveStep, setLeaveStep] = useState<'idle' | 'confirm' | 'leaving'>('idle');
  const [leaveMsg, setLeaveMsg] = useState('');
  // End-of-night rating: this guest's own 1 to 5 (null until they tap one), read back for a returning guest.
  const [myRating, setMyRating] = useState<number | null>(null);
  const [rateMsg, setRateMsg] = useState('');
  const [sq, setSq] = useState('');
  const [results, setResults] = useState<any[]>([]);
  const [showDrop, setShowDrop] = useState(false);
  const [added, setAdded] = useState<Set<string>>(new Set());
  const [src, setSrc] = useState('');
  const timer = useRef<any>(null);
  const dropRef = useRef<HTMLDivElement>(null);

  // What it does: every 1.5 seconds pulls the room and changes only what changed, so playback does not restart.
  // Catch it: "Why polling instead of WebSockets, and how do you stop a poll from restarting the video?"
  // Card: docs/cards/polling-sync.md
  const poll = useCallback(() => {
    // STEP: one GET returns members, queue, summary and now playing
    api(`/party/${code}/poll`).then(d => {
      setMembers(d.members || []);
      // DECISION: an empty queue in a reply never wipes the one on screen
      if (d.queue?.length) setQueue(d.queue);
      setSummary(d.ai_summary || '');
      // DECISION: now playing goes to <Player>, which keeps it unless seq or updated_at moved on
      setIncomingNp(d.now_playing || null);
      setUpNextId(d.up_next_track_id ?? null);
    }).catch(() => {});
  }, [code]);

  // LOOP: poll now, then every POLL_INTERVAL_MS (1.5 s) until the page closes
  useEffect(() => { rememberUtm(window.location.search); }, []);
  // A guest who reloads or comes back keeps their seat: the stored key is checked with the server.
  // With no answer (offline, a 502 during a deploy) it says so and tries again after the next poll interval,
  // up to RESTORE_MAX_TRIES times; then the join form shows with GAVE_UP_MESSAGE and the key stays stored.
  useEffect(() => {
    let stopped = false;
    // The stored key is read after hydration (the server render has no localStorage), so this effect sets the state.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (!hasStoredSeat(code)) { setRestoring('done'); return; }
    setRestoring('checking');
    restoreWithRetry(code, api, {
      onOffline: () => setRestoreMsg(RETRYING_MESSAGE),
      wait: () => new Promise(r => setTimeout(r, POLL_INTERVAL_MS)),
      stopped: () => stopped,
    }).then(r => {
      if (stopped) return;
      if (typeof r === 'object') adopt(r);
      setRestoreMsg(r === 'offline' ? GAVE_UP_MESSAGE : ''); setRestoring('done');
    });
    return () => { stopped = true; };
  }, [code]);
  useEffect(() => { api('/genres').then(d => setGenres(d.genres)).catch(() => {}); poll(); const i = setInterval(poll, POLL_INTERVAL_MS); return () => clearInterval(i); }, [poll]);
  useEffect(() => {
    const h = (e: MouseEvent) => { if (dropRef.current && !dropRef.current.contains(e.target as Node)) setShowDrop(false); };
    document.addEventListener('mousedown', h); return () => document.removeEventListener('mousedown', h);
  }, []);

  useEffect(() => {
    if (!userKey) return;
    api(`/party/${code}/my-rating`, { headers: { 'X-User-Key': userKey } }).then(d => setMyRating(d.rating ?? null)).catch(() => {});
  }, [code, userKey]);

  function adopt(g: Guest) { setUserId(g.userId); setUserKey(g.userKey); setUserName(g.name); setVoted(g.votes); }

  // After the seat check gave up: the same stored key, checked once more, with no name needed.
  async function retrySeat() {
    setJoining(true); setJoinMsg('');
    const back = await restoreGuest(code, api);
    if (typeof back === 'object') { adopt(back); setRestoreMsg(''); poll(); }
    else if (back === 'none') { setRestoreMsg(''); setJoinMsg('Your seat was not found. Enter your name to join.'); }
    setJoining(false);
  }

  async function joinParty() {
    if (!userName.trim()) return;
    setJoining(true); setJoinMsg(''); setRestoreMsg('');
    try {
      // A key from an earlier visit is the same seat, never a new one: use it instead of joining again.
      const back = await restoreGuest(code, api);
      if (typeof back === 'object') { adopt(back); poll(); }
      else if (back === 'offline') setJoinMsg('Could not reach the party. Check your connection and try again.');
      else {
        const d = await api(`/party/${code}/join`, { method: 'POST', body: JSON.stringify({ display_name: userName.trim(), genre: selGenre, utm: loadUtm() }) });
        saveUserKey(code, d.user_key || ''); setUserId(d.user_id); setUserKey(d.user_key || ''); poll();
      }
    } catch (e) { setJoinMsg(joinErrorMessage(e)); }
    setJoining(false);
  }

  async function vote(tid: string, v: number) {
    if (voted[tid] === v) return;
    try {
      const d = await api(`/party/${code}/vote`, { method: 'POST', headers: { 'X-User-Key': userKey }, body: JSON.stringify({ track_id: tid, value: v }) });
      setVoted(p => ({ ...p, [tid]: v })); setVoteMsg('');
      if (d.queue) setQueue(d.queue);
    } catch (e) { setVoteMsg(voteErrorMessage(e)); }
  }

  // One tap; tapping another number changes it. The server keeps one rating per guest.
  async function rate(v: number) {
    if (myRating === v) return;
    try {
      await api(`/party/${code}/rate`, { method: 'POST', headers: { 'X-User-Key': userKey }, body: JSON.stringify({ value: v }) });
      setMyRating(v); setRateMsg('');
    } catch (e) { setRateMsg(rateErrorMessage(e)); }
  }

  async function leave() {
    setLeaveStep('leaving'); setLeaveMsg('');
    const r = await leaveParty(code, userKey, api);
    if (r === 'left') {
      setUserId(''); setUserKey(''); setVoted({}); setAdded(new Set()); setMyRating(null); setRateMsg('');
      setJoinMsg('You left the party. Your votes and added songs stay.');
    } else setLeaveMsg('Could not reach the party. Check your connection and try again.');
    setLeaveStep('idle');
  }

  function onSearch(val: string) {
    setSq(val);
    if (timer.current) clearTimeout(timer.current);
    if (!val.trim()) { setResults([]); setShowDrop(false); return; }
    timer.current = setTimeout(async () => {
      try {
        const d = await api('/search', { method: 'POST', body: JSON.stringify({ query: val.trim(), limit: 10 }) });
        setResults(d.results || []); setSrc(d.source || ''); setShowDrop(true);
      } catch {}
    }, 300);
  }

  async function queueNext(t: any) {
    const name = userName.trim() || 'Guest';
    try {
      const d = await api(`/party/${code}/queue-next?added_by=${encodeURIComponent(name)}`, { method: 'POST', headers: { 'X-User-Key': userKey }, body: JSON.stringify({
        id: t.id, name: t.name, artist: t.artist, genres: t.genres || [],
        energy: t.energy || 0.5, danceability: t.danceability || 0.5, popularity: t.popularity || 0.5,
        uri: t.uri || null, album_art: t.album_art || null, youtube_id: t.youtube_id || null
      }) });
      if (d.added) { setAdded(p => new Set(p).add(t.id)); poll(); }
    } catch {}
  }

  async function addTrack(t: any) {
    const name = userName.trim() || 'Guest';
    try {
      const d = await api(`/party/${code}/add-track?added_by=${encodeURIComponent(name)}`, { method: 'POST', headers: { 'X-User-Key': userKey }, body: JSON.stringify({
        id: t.id, name: t.name, artist: t.artist, genres: t.genres || [],
        energy: t.energy || 0.5, danceability: t.danceability || 0.5, popularity: t.popularity || 0.5,
        uri: t.uri || null, album_art: t.album_art || null, youtube_id: t.youtube_id || null
      }) });
      if (d.added) { setAdded(p => new Set(p).add(t.id)); poll(); }
    } catch {}
  }

  // Separate user-added tracks from ML-generated
  const userAdded = queue.filter(q => (q.reasons || []).some((r: string) => r.startsWith('added by')));
  const nextTrack = upNextId ? queue.find(q => q.track_id === upNextId) : null;
  const energy = energyTransitions(queue);

  if (!userId && restoring !== 'done') {
    return <div className="container">{restoring === 'checking' &&
      <p role="status" style={{ color: 'var(--tx2)', textAlign: 'center', paddingTop: 50 }}>{restoreMsg || 'Rejoining the party...'}</p>}</div>;
  }

  // A stored seat key is a way back in even when the room looks full: Join checks it before joining.
  const full = members.length >= MAX_GUESTS && !loadUserKey(code);

  if (!userId) {
    return (
      <div className="container">
        <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', paddingTop: 50 }}>
          <h1 style={{ fontSize: 26, marginBottom: 4 }}>Join Party</h1>
          <span className="code" style={{ fontSize: 16, marginBottom: 28 }}>{code}</span>
          <p style={{ color: 'var(--tx2)', marginBottom: 8, fontSize: 13 }}>{members.length} already here</p>
          {restoreMsg && hasStoredSeat(code) && (
            <div role="status" style={{ textAlign: 'center', marginBottom: 18, maxWidth: 320 }}>
              <p style={{ color: 'var(--tx)', fontSize: 13, marginBottom: 10 }}>{restoreMsg}</p>
              <button className="btn btn-secondary" onClick={retrySeat} disabled={joining}>Try my seat again</button>
            </div>
          )}
          <input className="input" placeholder="Your name" value={userName} maxLength={40}
            onChange={e => setUserName(e.target.value)}
            style={{ maxWidth: 300, marginBottom: 18, textAlign: 'center', fontSize: 16 }}
            onKeyDown={e => e.key === 'Enter' && joinParty()} />
          <p style={{ color: 'var(--tx2)', fontSize: 12, marginBottom: 10 }}>Pick a genre (optional)</p>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, justifyContent: 'center', maxWidth: 460 }}>
            {genres.map(g => (
              <button key={g} className={`user-chip ${selGenre === g ? 'active' : ''}`}
                onClick={() => setSelGenre(selGenre === g ? '' : g)}>{g}</button>
            ))}
          </div>
          <button className="btn btn-primary" onClick={joinParty} disabled={!userName.trim() || joining || full}
            style={{ marginTop: 24, padding: '12px 36px', fontSize: 15, borderRadius: 24 }}>
            {full ? 'Party is full' : joining ? 'Joining...' : 'Join the Party'}
          </button>
          {joinMsg && <p role="alert" style={{ marginTop: 14, fontSize: 13, color: 'var(--tx)', textAlign: 'center' }}>{joinMsg}</p>}
        </div>
      </div>
    );
  }

  return (
    <div className="container">
      <div className="page-header">
        <h1>Party</h1><span className="code">{code}</span>
        <span style={{ fontSize: 12, color: 'var(--tx2)', marginLeft: 'auto' }}>{members.length} listeners</span>
        {leaveStep === 'idle' && <button className="btn btn-sm btn-secondary" onClick={() => setLeaveStep('confirm')}>Leave</button>}
      </div>

      {leaveStep !== 'idle' && (
        <div className="card" role="alertdialog" aria-labelledby="leave-q">
          <p id="leave-q" style={{ fontSize: 14, marginBottom: 12 }}>Leave the party? Your seat goes to someone else. Your votes and added songs stay.</p>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <button className="btn btn-primary" onClick={leave} disabled={leaveStep === 'leaving'}>{leaveStep === 'leaving' ? 'Leaving...' : 'Yes, leave'}</button>
            <button className="btn btn-secondary" onClick={() => setLeaveStep('idle')} disabled={leaveStep === 'leaving'}>Stay</button>
          </div>
        </div>
      )}
      {leaveMsg && <p role="alert" style={{ margin: '0 0 14px', fontSize: 13, color: 'var(--tx)', textAlign: 'center' }}>{leaveMsg}</p>}

      <div className="card">
        <div className="card-title">In the room</div>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
          {members.map((m: any) => (
            <span key={m.id} className={`user-chip ${m.id === userId ? 'active' : ''}`}>
              {m.display_name}{m.genre && <span className="tag" style={{ marginLeft: 4 }}>{m.genre}</span>}
            </span>
          ))}
        </div>
      </div>

      {/* Search */}
      <div className="card" ref={dropRef} style={{ position: 'relative' }}>
        <div className="card-title">Search Songs {src.includes('spotify') && <span className="tag green">Spotify</span>}{src.includes('youtube') && <span className="tag" style={{ background: 'rgba(255,0,0,0.1)', color: '#f44', marginLeft: 4 }}>YouTube</span>}</div>
        <input className="input" placeholder="Search any song or artist..." value={sq}
          onChange={e => onSearch(e.target.value)} onFocus={() => results.length > 0 && setShowDrop(true)} />
        {showDrop && results.length > 0 && (
          <div className="search-drop">{results.map((t: any) => (
            <div key={t.id} className="search-item">
              {t.album_art ? <img src={t.album_art} alt="" /> : <div className="placeholder">&#9835;</div>}
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ fontWeight: 600, fontSize: 14, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{t.name}</div>
                <div style={{ fontSize: 12, color: 'var(--tx2)' }}>{t.artist} {t.youtube_id ? <span style={{ color: '#f44', fontWeight: 700 }}> YT</span> : t.uri ? <span style={{ color: '#1DB954', fontWeight: 700 }}> Spotify</span> : null}</div>
              </div>
              <button className="btn btn-sm btn-primary" onClick={() => addTrack(t)} disabled={added.has(t.id)} style={{ padding: '4px 12px' }}>{added.has(t.id) ? '✓' : '+ Add'}</button>
                <button className="btn btn-sm btn-secondary" onClick={() => queueNext(t)} style={{ padding: '4px 8px', fontSize: 11 }}>Next</button>
            </div>
          ))}</div>
        )}
      </div>

      {/* User-added songs section */}
      {userAdded.length > 0 && (
        <div className="card" style={{ borderColor: 'rgba(124,92,252,0.3)' }}>
          <div className="card-title" style={{ color: 'var(--ac)' }}>Added by listeners ({userAdded.length})</div>
          {userAdded.map((item: any) => (
            <div key={item.track_id} className="track-row" style={{ padding: '8px 10px' }}>
              <div className="track-info">
                <div className="track-name">{item.name}</div>
                <div className="track-artist">{item.artist}</div>
                <div className="track-meta">
                  {(item.reasons || []).filter((r: string) => r.startsWith('added by')).map((r: string) => (
                    <span key={r} className="tag accent">{r}</span>
                  ))}
                </div>
              </div>
              <div className="track-votes">
                <button className={`btn-vote up ${voted[item.track_id] === 1 ? 'active' : ''}`} onClick={() => vote(item.track_id, 1)}>▲</button>
                <span className={`vote-count ${item.votes > 0 ? 'positive' : item.votes < 0 ? 'negative' : 'zero'}`} style={{ fontSize: 16, fontWeight: 800 }}>{item.votes > 0 ? `+${item.votes}` : item.votes}</span>
                <button className={`btn-vote down ${voted[item.track_id] === -1 ? 'active' : ''}`} onClick={() => vote(item.track_id, -1)}>▼</button>
              </div>
            </div>
          ))}
        </div>
      )}

      {summary && <div className="summary-box">{summary}</div>}

      {voteMsg && <p role="alert" style={{ margin: '0 0 14px', fontSize: 13, color: 'var(--tx)', textAlign: 'center' }}>{voteMsg}</p>}

      {/* Full Queue */}
      {queue.length > 0 ? (
        <div className="card" style={{ padding: '8px 0' }}>
          <div className="card-title" style={{ padding: '0 14px' }}>Queue · {queue.length} tracks</div>
          {queue.map((item: any, idx: number) => {
            const isPlaying = npId === item.track_id;
            const isUserAdded = (item.reasons || []).some((r: string) => r.startsWith('added by'));
            return (
              <div key={item.track_id} className="track-row"
                style={isPlaying ? { background: 'var(--acd)' } : isUserAdded ? { background: 'rgba(124,92,252,0.05)' } : {}}>
                <span className="track-rank" style={isPlaying ? { color: 'var(--gn)' } : {}}>{isPlaying ? <PlayIcon size={12} /> : idx + 1}</span>
                <div className="track-info">
                  <div className="track-name">{item.name}</div>
                  <div className="track-artist">{item.artist}</div>
                  <div className="track-meta">
                    {(item.genres || []).slice(0, 2).map((g: string) => <span key={g} className="tag">{g}</span>)}
                    {energy[item.track_id] && <span className={`tag${energy[item.track_id].big ? ' warn' : ''}`} title={energyLabel(energy[item.track_id])} aria-label={energyLabel(energy[item.track_id])}>{energyText(energy[item.track_id])}</span>}
                    {(item.reasons || []).filter((r: string) => r.startsWith('added by')).map((r: string) => (
                      <span key={r} className="tag accent">{r}</span>
                    ))}
                    {isPlaying && <span className="tag green">playing</span>}
                    {nextTrack && nextTrack.track_id === item.track_id && <span className="tag" style={{ background: 'rgba(96,165,250,0.15)', color: 'var(--bl)' }}>up next</span>}
                  </div>
                </div>
                <div className="track-votes">
                  <button className={`btn-vote up ${voted[item.track_id] === 1 ? 'active' : ''}`} onClick={() => vote(item.track_id, 1)}>▲</button>
                  <span className={`vote-count ${item.votes > 0 ? 'positive' : item.votes < 0 ? 'negative' : 'zero'}`} style={{ fontSize: 16, fontWeight: 800 }}>{item.votes > 0 ? `+${item.votes}` : item.votes}</span>
                  <button className={`btn-vote down ${voted[item.track_id] === -1 ? 'active' : ''}`} onClick={() => vote(item.track_id, -1)}>▼</button>
                </div>
              </div>
            );
          })}
        </div>
      ) : (
        <div className="card" style={{ textAlign: 'center', padding: 36, color: 'var(--tx2)' }}>Waiting for the host to generate the queue...</div>
      )}

      <div className="card">
        <div className="card-title" id="rate-q">End of the night: how was the music?</div>
        <div role="group" aria-labelledby="rate-q" style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          {RATING_VALUES.map(v => (
            <button key={v} className={`btn ${myRating === v ? 'btn-primary' : 'btn-secondary'}`} aria-pressed={myRating === v}
              aria-label={`${v} of 5, ${RATING_WORDS[v]}`} onClick={() => rate(v)}>{v}</button>
          ))}
        </div>
        <p style={{ fontSize: 12, color: 'var(--tx2)', marginTop: 8 }}>
          1 is {RATING_WORDS[1]}, 5 is {RATING_WORDS[5]}. {myRating ? 'Thanks! Tap another number to change it.' : 'The host sees only the totals, never your answer.'}
        </p>
        {rateMsg && <p role="alert" style={{ marginTop: 8, fontSize: 13, color: 'var(--tx)' }}>{rateMsg}</p>}
      </div>

      <Player code={code} canControl={false} incoming={incomingNp} hasSpotify={false} hasQueue={queue.length > 0}
        upNextName={nextTrack?.name ?? null} onNowPlaying={onNowPlaying} />
    </div>
  );
}
