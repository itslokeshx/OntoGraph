import { useState } from 'react';
export function useWishlist() {
  const [saved, setSaved] = useState<string[]>([]);
  return { saved, setSaved };
}
