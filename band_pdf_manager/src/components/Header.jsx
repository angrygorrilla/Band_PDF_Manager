import { useAuth0 } from "@auth0/auth0-react";

// The bar across the top: the app's name, and who is logged in with a way to log out (or in).
const Header = () => {
  const { isAuthenticated, isLoading, user, loginWithRedirect, logout } = useAuth0();

  return (
    <header className="app-header">
      <a className="brand" href="/">
        <img src="/favicon.svg" alt="" width="28" height="28" />
        Band PDF Manager
      </a>
      {!isLoading && (
        <div className="account">
          {isAuthenticated ? (
            <>
              {user?.picture && <img className="avatar" src={user.picture} alt="" width="28" height="28" />}
              <span className="account-name">{user?.name || user?.email}</span>
              <button onClick={() => logout({ logoutParams: { returnTo: window.location.origin } })}>
                Log out
              </button>
            </>
          ) : (
            <button className="primary" onClick={() => loginWithRedirect()}>Log in</button>
          )}
        </div>
      )}
    </header>
  );
};

export default Header;
