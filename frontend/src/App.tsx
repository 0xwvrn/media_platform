import React from 'react';
import { AuthProvider, useAuth } from './context/AuthContext';
import { AuthCard } from './components/AuthCard';
import { HomePage } from './pages/Home';

const RootView: React.FC = () => {
  const { isAuthenticated } = useAuth();
  return isAuthenticated ? <HomePage /> : <AuthCard />;
};

export default function App() {
  return (
    <AuthProvider>
      <RootView />
    </AuthProvider>
  );
}