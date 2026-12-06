import React from 'react';
export function AddressSelector({ selected, onSelect }: { selected: string; onSelect: (id: string) => void }) {
  return (
    <select value={selected} onChange={(e) => onSelect(e.target.value)}>
      <option value="addr_default">Primary Address</option>
      <option value="addr_office">Office Address</option>
    </select>
  );
}
