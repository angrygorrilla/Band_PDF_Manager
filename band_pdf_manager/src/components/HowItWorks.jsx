// How to use the app, what it puts in Google Drive, and the limits worth knowing.
// Shown in full on the welcome page, and folded away under the tools once logged in.

const STEPS = [
  ["Connect Google Drive", "The app can only see the files and folders it creates. It never sees anything else in your Drive."],
  ["Upload a full score", "One PDF with every part in it, as it came off the scanner. Up to 100 MB."],
  ["Let it read the pages", "It reads the part name printed on each page, such as “Clarinet” or “Horn 1”, and works out where each part starts and ends. This usually takes under a minute."],
  ["Check the parts", "You see every page with the part it was given. Fix a name, move a page, or leave a page out. You can also rename the piece, then save."],
  ["Find them in Drive", "Each part is saved as its own PDF, ready to share with the player."],
];

const DriveTree = () => (
  <figure className="drive-tree">
    <ul aria-label="Folders and files the app creates in Google Drive">
      <li>
        <span className="folder">My Drive</span>
        <ul>
          <li>
            <span className="folder">Band PDF Manager</span> <span className="note">made when you connect Drive</span>
            <ul>
              <li>
                <span className="folder">Humoreske</span> <span className="note">one folder per score, named after the piece</span>
                <ul>
                  <li><span className="file">Humoreske.pdf</span> <span className="note">the full score, with a bookmark for each part</span></li>
                  <li><span className="file">Humoreske - Clarinet.pdf</span></li>
                  <li><span className="file">Humoreske - Horn 1.pdf</span></li>
                  <li><span className="file">Humoreske - Tuba.pdf</span> <span className="note">… one PDF per part</span></li>
                </ul>
              </li>
            </ul>
          </li>
        </ul>
      </li>
    </ul>
  </figure>
);

const HowItWorks = () => (
  <div className="how-it-works">
    <section aria-labelledby="steps-title">
      <h2 id="steps-title">How it works</h2>
      <ol className="steps">
        {STEPS.map(([title, text]) => (
          <li key={title}>
            <strong>{title}</strong>
            <span>{text}</span>
          </li>
        ))}
      </ol>
    </section>

    <section aria-labelledby="drive-title">
      <h2 id="drive-title">What it puts in your Google Drive</h2>
      <DriveTree />
      <p className="hint">
        Each saved score appears under “Your scores” here, with links to its folder and parts. Saving the same
        score again makes a new folder; it doesn’t change the old one. If you delete a score’s folder in Drive,
        it drops off the list.
      </p>
    </section>

    <section aria-labelledby="notes-title">
      <h2 id="notes-title">Good to know</h2>
      <ul className="notes">
        <li>A score waiting for you to check is kept for 14 days. After that it’s removed, and you’d upload it again.</li>
        <li>Your PDF and its page images are deleted from our servers once the parts are saved, and within 15 days in any case.</li>
        <li>A score that is already split can be uploaded too: zip its folder, and upload the .zip file.</li>
        <li>A score that is in your Drive already can be added to your scores. Its files stay where they are, and removing it leaves them alone.</li>
        <li>For a concert, each section gets a folder with copies of its parts, shared with the addresses you list. See the Concerts tab.</li>
        <li>The app can read 1,000 pages a month in all. A score that would go past that can be read next month.</li>
        <li>If the PDF has several copies of a part, one for each player, the app saves one and tells you how many there were.</li>
        <li>Disconnecting Google Drive stops the app’s access. The files it made stay in your Drive.</li>
      </ul>
      <p className="hint">
        More in the <a href="/privacy.html">privacy policy</a>.
      </p>
    </section>
  </div>
);

export default HowItWorks;
