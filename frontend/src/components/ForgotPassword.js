import React, { useState } from 'react';
import { Link } from 'react-router-dom';
import { API_URL } from '../config'; // Ensure this import exists

const ForgotPassword = () => {
  const [email, setEmail] = useState('');
  const [loading, setLoading] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');

  const handleSubmit = async (e) => {
    e.preventDefault();
    setLoading(true);
    setError('');
    setMessage('');

    try {
      // Note: Backend expects 'email' as a query param or body depending on implementation.
      // Based on our previous backend code: @app.post("/auth/forgot-password") ... email: str
      // FastAPI treats simple types in POST as Query Params by default unless wrapped in Body().
      // Let's send it as JSON body to be safe, assuming we update backend to expect Body if needed, 
      // OR just append to URL if backend strictly uses Query Param.
      
      // SAFEST APPROACH FOR FASTAPI SIMPLE TYPES: Append to URL as query param
      const response = await fetch(`${API_URL}/auth/forgot-password?email=${encodeURIComponent(email)}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
      });

      const data = await response.json();

      if (!response.ok) {
        throw new Error(data.detail || 'Failed to send reset link.');
      }

      // Always show success message to prevent user enumeration
      setMessage('If an account exists for this email, a password reset link has been sent. Please check your inbox.');
      
    } catch (err) {
      setError(err.message || 'Network error. Please try again.');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div style={{ minHeight: '100vh', backgroundColor: '#F9FAFB', display: 'flex', alignItems: 'center', justifyContent: 'center', padding: '1rem' }}>
      <div style={{ background: 'white', borderRadius: '20px', padding: '2.5rem', maxWidth: '420px', width: '100%', boxShadow: '0 4px 20px rgba(0,0,0,0.08)' }}>
        
        <h2 style={{ color: '#111827', margin: '0 0 1rem', textAlign: 'center' }}>Forgot Password?</h2>
        <p style={{ color: '#6B7280', marginBottom: '1.5rem', textAlign: 'center', fontSize: '0.95rem' }}>
          Enter your registered email address below and we'll send you instructions to reset your password.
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
            <label style={{ display: 'block', marginBottom: '0.5rem', fontWeight: '600', color: '#374151' }}>Email Address</label>
            <input
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="you@example.com"
              required
              style={{
                width: '100%',
                padding: '0.85rem',
                border: '1px solid #D1D5DB',
                borderRadius: '10px',
                fontSize: '1rem',
                outline: 'none',
                transition: 'border-color 0.2s'
              }}
              onFocus={(e) => e.target.style.borderColor = '#2E7D32'}
              onBlur={(e) => e.target.style.borderColor = '#D1D5DB'}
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
              fontSize: '1rem',
              transition: 'background 0.2s'
            }}
          >
            {loading ? 'Sending...' : 'Send Reset Link'}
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

export default ForgotPassword;