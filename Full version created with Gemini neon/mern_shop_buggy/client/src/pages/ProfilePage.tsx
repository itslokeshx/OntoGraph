import React from 'react';
import { useAuth } from '@/hooks/useAuth';
export function ProfilePage() {
  const { user } = useAuth();
  return <div>{user ? user.email : 'Guest'}</div>;
}
