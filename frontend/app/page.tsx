'use client';
import { useEffect, useState } from 'react';
import { useRouter } from 'next/navigation';
import { api, saveHostKey } from '../lib/api';
import { errorMessage } from '../lib/errors';
import { rememberUtm } from '../lib/utm';
import { NoteMark } from './components/Icons';

export default function Home() {
  const router = useRouter();
  const [joinCode, setJoinCode] = useState('');
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState('');
  useEffect(() => { rememberUtm(window.location.search); }, []);  // campaign tags travel to the join page

  async function create() {
    setCreating(true);
    setCreateError('');
    try {
      const d = await api('/party/create', { method: 'POST', body: JSON.stringify({ host_id: 'host', theme: 'party' }) });
      saveHostKey(d.code, d.host_key);
      router.push(`/host/${d.code}`);
    } catch (e) { setCreateError(errorMessage(e, 'Could not create a party. Check your connection and try again.')); }
    setCreating(false);
  }

  return (
    <div className="landing">
      <NoteMark size={52} className="landing-mark" />
      <h1>AI Playlist Mixer</h1>
      <p className="sub">Everyone joins. AI blends your tastes. The group votes. No more music dictators.</p>
      <button className="btn btn-primary" onClick={create} disabled={creating} style={{ padding: '14px 36px', fontSize: 16, borderRadius: 24 }}>
        {creating ? 'Creating...' : 'Create a Party'}
      </button>
      {createError && <p role="alert" style={{ marginTop: 12, color: 'var(--tx)' }}>{createError}</p>}
      <div style={{ display: 'flex', gap: 8, marginTop: 24 }}>
        <input className="input" placeholder="PARTY CODE" maxLength={6} value={joinCode}
          onChange={e => setJoinCode(e.target.value.toUpperCase())}
          onKeyDown={e => e.key === 'Enter' && joinCode.length >= 4 && router.push(`/party/${joinCode}`)}
          style={{ width: 160, textAlign: 'center', fontFamily: 'monospace', fontSize: 16, letterSpacing: 3 }} />
        <button className="btn btn-secondary" onClick={() => joinCode.length >= 4 && router.push(`/party/${joinCode}`)}>Join</button>
      </div>
      <p style={{ marginTop: 10, fontSize: 12, color: 'var(--tx2)' }}>Enter a code to join as guest</p>
    </div>
  );
}
