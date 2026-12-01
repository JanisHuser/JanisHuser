// CV template. Data comes from cv.yaml via scripts/build.py (-> site/cv.json).
// Build locally: python scripts/build.py && typst compile cv.typ site/cv.pdf

#let cv = json("site/cv.json")
#let accent = rgb("#1f4e79")

// Metadata + keywords help ATS / AI tools index the PDF.
#set document(title: cv.name + " – CV – " + cv.title, author: cv.name,
  keywords: cv.skills.map(s => s.items).flatten())
#set page(paper: "a4", margin: (x: 1.8cm, y: 1.6cm))
#set text(font: ("Inter", "Helvetica Neue", "Helvetica", "Arial", "Liberation Sans", "DejaVu Sans"), size: 10pt, lang: "en")
#set par(justify: false, leading: 0.6em)

#let section(title) = {
  v(0.9em)
  // sticky: never leave a heading alone at the bottom of a page
  block(sticky: true, below: 0.5em, {
    text(size: 11pt, weight: "bold", fill: accent, upper(title))
    v(-0.6em)
    line(length: 100%, stroke: 0.5pt + accent)
  })
}

#let period(e) = {
  let s = str(e.at("start", default: ""))
  let en = str(e.at("end", default: ""))
  if s == "" { en } else { s + " – " + en }
}

#let entry(left-top, right-top, left-bottom, right-bottom) = {
  grid(
    columns: (1fr, auto),
    row-gutter: 0.4em,
    text(weight: "bold", left-top), align(right, text(fill: luma(90), right-top)),
    text(style: "italic", left-bottom), align(right, text(fill: luma(90), right-bottom)),
  )
}

// Header
#align(center)[
  #text(size: 22pt, weight: "bold", cv.name) \
  #v(-0.3em)
  #text(size: 12pt, fill: accent, cv.title)
  #v(0.1em)
  #{
    let c = cv.at("contact", default: (:))
    let parts = (cv.location,)
    if c == none { c = (:) }
    if "email" in c { parts.push(link("mailto:" + c.email, c.email)) }
    if "github" in c { parts.push(link("https://github.com/" + c.github, "github.com/" + c.github)) }
    if "linkedin" in c { parts.push(link("https://linkedin.com/in/" + c.linkedin, "linkedin.com/in/" + c.linkedin)) }
    if "website" in c { parts.push(link(c.website, c.website.replace("https://", ""))) }
    text(size: 9pt, fill: luma(70), parts.join("  |  "))
  }
]

#section("Professional Summary")
#cv.summary

#section("Work Experience")
#for job in cv.experience {
  entry(job.role, period(job), job.company, job.at("location", default: ""))
  list(..job.at("highlights", default: ()))
  v(0.4em)
}

#section("Education")
#for ed in cv.education {
  entry(ed.degree, period(ed), ed.school, "")
  v(0.4em)
}

#section("Skills")
#grid(
  columns: (auto, 1fr),
  column-gutter: 1em,
  row-gutter: 0.6em,
  ..cv.skills.map(s => (text(weight: "bold", s.category), s.items.join(", "))).flatten()
)

#if "languages" in cv [
  #section("Languages")
  #cv.languages.map(l => [*#l.name* (#l.level)]).join("  ·  ")
]

#if "interests" in cv [
  #section("Interests")
  #cv.interests.join("  ·  ")
]

#if cv.projects.featured.len() > 0 [
  #section("Projects")
  #for p in cv.projects.featured {
    grid(
      columns: (1fr, auto),
      text(weight: "bold", link(p.url, p.name)) + if p.description != "" [ — #p.description ],
      align(right, text(fill: luma(90), if p.language != none { p.language } else { "" })),
    )
    v(0.2em)
  }
]
