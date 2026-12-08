import React, { useState, useEffect } from 'react';
import { useSearchParams, useNavigate, Link } from 'react-router-dom';
import { API_URL } from '../config';

const PASSWORD_GUIDANCE =
  'Use at least 8 characters, including an uppercase letter, a lowercase letter, a number, and a symbol. Avoid common passwords.';

const isStrongPassword = (value) =>
  value.length >= 8 &&
  /[A-Z]/.test(value) &&
  /[a-z]/.test(value) &&
  /\d/.test(value) &&
  /[!@#$%^&*(),.?":{}|<>]/.test(value) &&
  !['123456', 'password', 'qwerty', 'admin', 'letmein'].some((pattern) =>
    value.toLowerCase().includes(pattern)
  );

const getFriendlyError = (detail) => {
  const issues = Array.isArray(detail) ? detail : [detail];
  if (
    issues.some(
      (issue) =>
        issue &&
        typeof issue === 'object' &&
        Array.isArray(issue.loc) &&
        issue.loc.includes('new_password')
    )
  ) {
    return `Please choose a stronger password. ${PASSWORD_GUIDANCE}`;
  }

  if (typeof detail === 'string' && !detail.includes('[object Object]')) {
    if (detail.includes('Password must') || detail.startsWith('Value error')) {
      return `Please choose a stronger password. ${PASSWORD_GUIDANCE}`;
    }
    switch (detail) {
      case 'Invalid or expired reset token':
      case 'Reset link has expired':
      case 'Token already used':
        return 'This reset link is invalid, expired, or already used. Please request a new one.';
      case 'User not found':
        return 'We could not find this account. Please request a new reset link.';
      default:
        break;
    }
  }

  return 'We could not reset your password. Please check the link and try again.';
};

const ResetPassword = () => {
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [loading, setLoading] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  
  // Extract token and uid from URL
  const token = searchParams.get('token');
  const uid = searchParams.get('uid');

  useEffect(() => {
    if (!token || !uid) {
      setError('Invalid reset link. Please request a new one.');
    }
  }, [token, uid]);

  const handleSubmit = async (e) => {
    e.preventDefault();
    
    if (password !== confirmPassword) {
      setError('Passwords do not match.');
      return;
    }
    
    if (!isStrongPassword(password)) {
      setError(`Please choose a stronger password. ${PASSWORD_GUIDANCE}`);
      return;
    }

    setLoading(true);
    setError('');
    setMessage('');

    try {
      const response = await fetch(`${API_URL}/auth/reset-password`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          token: token,
          uid: parseInt(uid),
          new_password: password
        }),
      });

      const data = await response.json();

      if (!response.ok) {
        setError(getFriendlyError(data.detail));
        return;
      }

      setMessage('Password updated successfully! Redirecting to login...');
      
      // Wait 2 seconds then redirect to login
      setTimeout(() => {
        navigate('/login', { replace: true });
      }, 2000);

    } catch {
      setError('We could not reset your password. Please check your connection and try again.');
    } finally {
      setLoading(false);
    }
  };

  if (!token || !uid) {
    return (
      <div style={{ minHeight: '100vh', display: 'flex', alignItems: 'center', justifyContent: 'center', padding: '1rem' }}>
        <div style={{ background: 'white', padding: '2rem', borderRadius: '12px', textAlign: 'center', maxWidth: '400px' }}>
          <h2 style={{ color: '#B71C1C' }}>Invalid Link</h2>
          <p>The password reset link is invalid or expired.</p>
          <button onClick={() => navigate('/forgot-password')} style={{ marginTop: '1rem', padding: '0.5rem 1rem', background: '#2E7D32', color: 'white', border: 'none', borderRadius: '8px', cursor: 'pointer' }}>
            Request New Link
          </button>
        </div>
      </div>
    );
  }

  return (
    <div style={{ minHeight: '100vh', backgroundColor: '#F9FAFB', display: 'flex', alignItems: 'center', justifyContent: 'center', padding: '1rem' }}>
      <div style={{ background: 'white', borderRadius: '20px', padding: '2.5rem', maxWidth: '420px', width: '100%', boxShadow: '0 4px 20px rgba(0,0,0,0.08)' }}>
        
        <h2 style={{ color: '#111827', margin: '0 0 1rem', textAlign: 'center' }}>Set New Password</h2>
        <p style={{ color: '#6B7280', marginBottom: '1.5rem', textAlign: 'center', fontSize: '0.95rem' }}>
          Choose a strong password for your Afya Connect account.
        </p>

        {message && (
          <div style={{ background: '#E8F5E9', color: '#1B5E20', padding: '1rem', borderRadius: '8px', marginBottom: '1rem', fontSize: '0.9rem' }}>
            {message}
          </div>
        )}

        {error && (
          <div style={{ background: '#FFEBEE', color: '#B71C1C', padding: '1rem', borderRadius: '8px', marginBottom: '1rem', fontSize: '0.9rem' }}>
            {error}
          </div>
        )}

        <form onSubmit={handleSubmit}>
          <div style={{ marginBottom: '1.5rem' }}>
            <label style={{ display: 'block', marginBottom: '0.5rem', fontWeight: '600', color: '#374151' }}>New Password</label>
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Create a strong password"
              required
              minLength={8}
              style={{
                width: '100%',
                padding: '0.85rem',
                border: '1px solid #D1D5DB',
                borderRadius: '10px',
                fontSize: '1rem',
                outline: 'none'
              }}
            />
            <p style={{ color: '#6B7280', fontSize: '0.85rem', lineHeight: '1.5', margin: '0.5rem 0 0' }}>
              {PASSWORD_GUIDANCE} Use a unique password you do not use elsewhere.
            </p>
          </div>

          <div style={{ marginBottom: '1.5rem' }}>
            <label style={{ display: 'block', marginBottom: '0.5rem', fontWeight: '600', color: '#374151' }}>Confirm Password</label>
            <input
              type="password"
              value={confirmPassword}
              onChange={(e) => setConfirmPassword(e.target.value)}
              placeholder="Re-enter password"
              required
              minLength={8}
              style={{
                width: '100%',
                padding: '0.85rem',
                border: '1px solid #D1D5DB',
                borderRadius: '10px',
                fontSize: '1rem',
                outline: 'none'
              }}
            />
          </div>

          <button
            type="submit"
            disabled={loading}
            style={{
              width: '100%',
              padding: '0.85rem',
              background: loading ? '#A5D6A7' : '#2E7D32',
              color: 'white',
              border: 'none',
              borderRadius: '10px',
              fontWeight: '700',
              cursor: loading ? 'not-allowed' : 'pointer',
              fontSize: '1rem'
            }}
          >
            {loading ? 'Updating...' : 'Update Password'}
          </button>
        </form>

        <div style={{ marginTop: '1.5rem', textAlign: 'center' }}>
          <Link to="/login" style={{ color: '#2E7D32', textDecoration: 'none', fontWeight: '600', fontSize: '0.9rem' }}>
            ← Back to Login
          </Link>
        </div>
      </div>
    </div>
  );
};

export default ResetPassword;