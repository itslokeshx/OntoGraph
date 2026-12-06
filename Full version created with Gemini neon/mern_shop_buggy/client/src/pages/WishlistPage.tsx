import React from 'react';
import { useWishlist } from '@/hooks/useWishlist';
export function WishlistPage() {
  const { saved } = useWishlist();
  return <div>{saved.length} saved items</div>;
}
