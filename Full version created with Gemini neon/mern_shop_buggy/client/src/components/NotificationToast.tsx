import React from 'react';
export function NotificationToast({ message }: { message: string }) {
  return <div role="status">{message}</div>;
}
