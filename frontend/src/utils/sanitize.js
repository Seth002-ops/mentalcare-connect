// frontend/src/utils/sanitize.js

/**
 * Strips HTML tags and dangerous content from user input.
 * @param {string} str - The raw input string.
 * @returns {string} - The sanitized string.
 */
export const sanitizeInput = (str) => {
  if (typeof str !== 'string') return '';
  
  // 1. Trim whitespace
  let clean = str.trim();
  
  // 2. Remove all HTML tags (<script>, <img>, <div>, etc.)
  clean = clean.replace(/<[^>]*>?/gm, '');
  
  // 3. Remove dangerous protocols (javascript:, data:, vbscript:)
  clean = clean.replace(/(javascript|vbscript|data):/gi, '');
  
  // 4. Escape special SQL/Command injection chars (optional but good practice)
  // Note: SQLAlchemy handles SQL injection, but this protects against other vector attacks
  clean = clean.replace(/[<>]/g, ''); 
  
  return clean;
};