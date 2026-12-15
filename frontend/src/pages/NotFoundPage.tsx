import { Link } from 'react-router';

export function NotFoundPage() {
  return (
    <div className="space-y-3 py-8 text-center">
      <h1 className="text-2xl font-bold">Page not found</h1>
      <Link to="/" className="text-green-800 underline">
        Go to the home page
      </Link>
    </div>
  );
}
