import React from 'react';
import { Navbar } from '@/components/Navbar';
import { Footer } from '@/components/Footer';
import { CheckoutPage } from '@/pages/CheckoutPage';
import { CatalogPage } from '@/pages/CatalogPage';

export function App({ route }: { route: string }) {
  return (
    <main>
      <Navbar />
      {route === '/checkout' ? <CheckoutPage /> : <CatalogPage />}
      <Footer />
    </main>
  );
}
