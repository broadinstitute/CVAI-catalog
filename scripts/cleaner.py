import re

def clean_and_filter_pubmed(input_filename, output_filename):
    with open(input_filename, 'r', encoding='utf-8') as file:
        content = file.read()

    # 1. Define broad keyword roots to ensure high recall (we don't want to miss models)
    # Using \b ensures we match the start of the word (e.g., \bdevelop matches develop, developed, developing)
    # Exact words like \bnew\b require the whole word to match so we don't accidentally match "knew" or "news".
    keywords = [
        r"\bdevelop", r"\bdesign", r"\bcreate", r"\bbuild", r"\bconstruct", 
        r"\bengineer", r"\bformulate", r"\bdevise", r"\binvent", r"\bcraft", 
        r"\bassemble", r"\bsynthesiz", r"\bpropose", r"\bintroduce", r"\bpresent", 
        r"\bestablish", r"\bpioneer", r"\bunveil", r"\bdemonstrate", r"\boutline", 
        r"\bimplement", r"\btrain", r"\bdeploy", r"\bfine-tune", r"\badapt", 
        r"\btailor", r"\bcustom", r"\boptimiz", r"\bpre-train", r"\bnovel\b", 
        r"\bnew\b", r"\boriginal\b", r"\bbespoke\b", r"\bproprietary\b", 
        r"\bstate-of-the-art\b", r"\bsota\b", r"\bunprecedented\b", r"\bunique\b"
    ]
    # Compile a single, case-insensitive regex pattern for fast searching
    keyword_pattern = re.compile('|'.join(keywords), re.IGNORECASE)

    # 2. Split the document into blocks
    blocks = re.split(r'\n\s*\n', content)
    
    # 3. Group blocks by individual paper. 
    # PubMed lists start new papers with a number and a period (e.g., "1. ")
    papers = []
    current_paper = []
    for block in blocks:
        block = block.strip()
        if not block:
            continue
        
        # If block starts with a number followed by a period and space, it's a new paper
        if re.match(r'^\d+\.\s', block):
            if current_paper:
                papers.append(current_paper)
            current_paper = [block]
        else:
            if current_paper:
                current_paper.append(block)
            else:
                current_paper.append(block) # Catch anything at the very beginning
                
    if current_paper:
        papers.append(current_paper)

    filtered_and_cleaned_papers = []

    # 4. Process each paper
    for paper_blocks in papers:
        cleaned_blocks = []
        i = 0
        
        # Apply your cleaning rules
        while i < len(paper_blocks):
            block = paper_blocks[i]
            
            # Remove the Author List (the block right before "Author information:")
            if i + 1 < len(paper_blocks) and paper_blocks[i+1].startswith("Author information:"):
                i += 1 
                continue
                
            # Remove Author Information
            if block.startswith("Author information:"):
                i += 1 
                continue
                
            # Remove Conflict of Interest statement
            if block.startswith("Conflict of interest"):
                i += 1 
                continue

            # Remove Copyrights
            if block.startswith('©') or block.startswith('Copyright'):
                i += 1
                continue

            # Remove Updates
            if block.startswith('Update of'):
                i += 1
                continue

            # Remove Comments
            if block.startswith('Comment in'):
                i += 1
                continue
                
            # Filter out DOI, PMCID, and PMID lines from remaining blocks
            lines = block.split('\n')
            filtered_lines = []
            for line in lines:
                if re.match(r'^(DOI|PMCID|PMID):', line.strip()):
                    continue
                filtered_lines.append(line)
                
            # Rebuild the block
            filtered_block = '\n'.join(filtered_lines).strip()
            if filtered_block:
                cleaned_blocks.append(filtered_block)
                
            i += 1
            
        # 5. Check if the cleaned paper matches our keywords
        # Join the paper back into a single text string
        paper_text = '\n\n'.join(cleaned_blocks)
        
        # If it contains any of the keywords, add it to our final list
        if keyword_pattern.search(paper_text):
            filtered_and_cleaned_papers.append(paper_text)
        else:
            print(paper_text)

    # 6. Write the final filtered content to the new file
    with open(output_filename, 'w', encoding='utf-8') as file:
        # Separate individual papers with 3 newlines so they are easy to read
        file.write('\n\n\n'.join(filtered_and_cleaned_papers) + '\n')
        
    # Return stats to the console
    print(f"Original papers found: {len(papers)}")
    print(f"Papers kept after keyword filter: {len(filtered_and_cleaned_papers)}")

    prompt_start = '''
I have included ~50 papers (titles and abstracts are included) on ai used in cardioligy, taken from pubmed. Return a list of all papers that are:
- have developed a NEW AI model, that is truly cardioligy-related. Can be segmentation of heart chambers, classification for risk of a disease, etc. Not a review of other models/systems.
- The model is the primary focus of the paper.

In the list, include:
- paper name
- Doi
- AI model name
'''

        



if __name__ == "__main__":
    INPUT_FILE = "612-results.txt"   
    OUTPUT_FILE = "cleaned_results.txt" 
    
    try:
        clean_and_filter_pubmed(INPUT_FILE, OUTPUT_FILE)
        print(f"\nCleaning and filtering complete! Check '{OUTPUT_FILE}'.")
    except FileNotFoundError:
        print(f"Error: Could not find the file '{INPUT_FILE}'. Please ensure it is in the same folder as this script.")