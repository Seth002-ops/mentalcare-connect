import React, { useState, useEffect, useRef } from 'react';
import { useSearchParams, useNavigate } from 'react-router-dom';
import { API_URL } from '../config';
const VerifyEmail = () => {
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const [status, setStatus] = useState('loading');
  const [message, setMessage] = useState('');
  const hasRun = useRef(false); 

  useEffect(() => {
    if (hasRun.current) return; // Stop if already ran
    hasRun.current = true;

    const token = searchParams.get('token');
    const uid = searchParams.get('uid');

    if (!token || !uid) {
      setStatus('error');
      setMessage('Invalid verification link.');
      return;
    }
    
    fetch(`${API_URL}/auth/verify-email?token=${token}&uid=${uid}`)
      .then(res => res.json())
      .then(data => {
        if (data.status === 'success' || data.message?.includes('verified')) {
          setStatus('success');
          setMessage(data.message || 'Email verified successfully!');
          
          // Optional: Auto-redirect after 2 seconds
          setTimeout(() => navigate('/login'), 2000);
        } else {
          setStatus('error');
          setMessage(data.detail || data.message || 'Verification failed.');
        }
      })
      .catch(err => {
        console.error(err);
        setStatus('error');
        setMessage('Network error. Please check your connection.');
      });
  }, [searchParams, navigate]);
  return (
    <div style={{ minHeight: '100vh', backgroundColor: '#F9FAFB', display: 'flex', alignItems: 'center', justifyContent: 'center', padding: '1rem' }}>
      <div style={{ background: 'white', borderRadius: '20px', padding: '2.5rem', maxWidth: '420px', width: '100%', textAlign: 'center', boxShadow: '0 4px 20px rgba(0,0,0,0.08)' }}>
        {status === 'loading' && (
          <>
            <div style={{ fontSize: '2.5rem', marginBottom: '1rem' }}></div>
            <h2 style={{ color: '#111827', margin: '0 0 0.5rem' }}>Verifying...</h2>
            <p style={{ color: '#6B7280' }}>Please wait while we confirm your email.</p>
          </>
        )}
        {status === 'success' && (
          <>
            <div style={{ width: '64px', height: '64px', borderRadius: '50%', background: '#E8F5E9', display: 'flex', alignItems: 'center', justifyContent: 'center', margin: '0 auto 1rem', fontSize: '1.75rem' }}></div>
            <h2 style={{ color: '#1B5E20', margin: '0 0 0.5rem' }}>You're Verified!</h2>
            <p style={{ color: '#6B7280', margin: '0 0 1.5rem' }}>{message}</p>
            <button onClick={() => navigate('/login')} style={{ width: '100%', padding: '0.85rem', background: '#2E7D32', color: 'white', border: 'none', borderRadius: '10px', fontWeight: '700', cursor: 'pointer', fontSize: '0.95rem' }}>
              Go to Login
            </button>
          </>
        )}
        {status === 'error' && (
          <>
            <div style={{ fontSize: '2.5rem', marginBottom: '1rem' }}></div>
            <h2 style={{ color: '#991B1B', margin: '0 0 0.5rem' }}>Verification Failed</h2>
            <p style={{ color: '#6B7280', margin: '0 0 1.5rem' }}>{message}</p>
            <button onClick={() => navigate('/signup')} style={{ width: '100%', padding: '0.85rem', background: '#2E7D32', color: 'white', border: 'none', borderRadius: '10px', fontWeight: '700', cursor: 'pointer', fontSize: '0.95rem' }}>
              Try Again
            </button>
          </>
        )}
      </div>
    </div>
  );
};

export default VerifyEmail;