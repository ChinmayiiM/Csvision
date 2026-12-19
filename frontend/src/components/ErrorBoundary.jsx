import React from 'react';

export class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false, errorMessage: '' };
  }

  static getDerivedStateFromError(error) {
    return {
      hasError: true,
      errorMessage: error?.message || 'An unexpected rendering error occurred.',
    };
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className="container py-5">
          <div className="surface-card p-4 border-danger">
            <h1 className="h4 text-danger mb-2">Application Error</h1>
            <p className="text-secondary mb-3">{this.state.errorMessage}</p>
            <button
              type="button"
              className="btn btn-outline-primary btn-sm"
              onClick={() => window.location.reload()}
            >
              Reload Application
            </button>
          </div>
        </div>
      );
    }

    return this.props.children;
  }
}
