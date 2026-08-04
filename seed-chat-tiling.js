// ProofShot seed for Chat Tiling v1.0
// Sets up localStorage + user settings so the extension is active
localStorage.setItem('hermes_ext_settings', JSON.stringify({
  'hermes-ext-chat-tiling': { enabled: true },
  'chat-tiling-layout': '2x1'
}));

// Set the page to have a valid session so the extension can seed
localStorage.setItem('recent_sessions', JSON.stringify([
  { session_id: 'sid-demo-001', title: 'Demo Session', messages: ['Example hand analysis'] }
]));
