import React, { useState } from 'react';
export function SearchBar() {
  const [q, setQ] = useState('');
  return <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search products" />;
}
