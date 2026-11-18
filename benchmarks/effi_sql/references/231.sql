SELECT DISTINCT pr.snapts AS Age, p.docstate AS Gender, p.envtag AS Country FROM plant_record pr JOIN plants p ON pr.sitetie = p.sitekey
