import { useState } from 'react';
import { loginRequest } from '@/api/authApi';
export function useAuth() {
  const [user, setUser] = useState<{ email: string } | null>(null);
  async function login(email: string, password: string) { setUser(await loginRequest({ email, password })); }
  return { user, login };
}
